"""Phone simulator: uploads sync items exactly as the EcoLink app's sync queue will.

It plays a phone that was offline: it builds queued messages and SOS events (with some
SOS status updates), connects, publishes each item (QoS 1), waits for the cloud's
persisted ack, and re-sends unacknowledged items with a higher attempt number.
Results go to a CSV. All data is synthetic: never report it as experimental results.

Local broker:
    python -m ecolink_cloud.phone_sim local --host localhost --port 1883 --items 100

AWS (Cognito guest identity, basic flow, MQTT over WebSocket signed with SigV4 —
the same steps the app's AWS uploader performs):
    python -m ecolink_cloud.phone_sim aws --endpoint <xxx-ats.iot.REGION.amazonaws.com> \
        --region <REGION> --identity-pool-id <REGION:uuid> --role-arn <PhoneRoleArn> --items 20
"""

import argparse
import csv
import hashlib
import hmac
import json
import random
import threading
import time
import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from urllib.parse import quote

import paho.mqtt.client as mqtt

from .contract import ack_topic, sync_topic


def _iso(value: datetime) -> str:
    return value.isoformat(timespec="milliseconds").replace("+00:00", "Z")


# ------------------------------------------------------------------ test data

def make_items(count: int, node_id: str, peers: list[str], offline: timedelta,
               sos_share: float, rng: random.Random) -> list[dict]:
    """Queued sync items shaped exactly like the app's (see tests/fixtures), oldest first.

    Mix: outgoing messages (some later marked delivered), messages received from peers
    (metadata only), own and heard SOS events (some later resolved), saved locations, and one
    status report per peer.
    """
    now = datetime.now(UTC)
    items = []

    def new_id() -> str:
        return str(uuid.UUID(int=rng.getrandbits(128), version=4))

    for _ in range(count):
        created = now - offline * rng.random()
        lat, lon = round(6.9 + rng.uniform(-.05, .05), 6), round(80.8 + rng.uniform(-.05, .05), 6)
        roll = rng.random()
        if roll < sos_share:
            source = rng.choice([node_id, *peers])  # own SOS, or one heard from a peer
            own = source == node_id
            data = {"payload_version": 1, "id": new_id(), "source": source,
                    "status": "triggered" if own else "propagated",
                    "created_at": _iso(created) if own or rng.random() > 0.1 else None,
                    "received_at": None if own else _iso(created + timedelta(seconds=2)),
                    "location": {"lat": lat, "lon": lon, "accuracy": 12.0}, "simulated": False}
            items.append(_item("sosEvent", "create", data, node_id, created))
            if own and rng.random() < 0.5:                  # later resolved by the user
                items.append(_item("sosEvent", "update", data | {"status": "resolved"},
                                   node_id, created))
        elif roll < sos_share + 0.15:
            data = {"payload_version": 1, "id": new_id(), "lat": lat, "lon": lon, "accuracy": 8.0,
                    "altitude": round(rng.uniform(300, 2000), 1), "recorded_at": _iso(created)}
            items.append(_item("location", "create", data, node_id, created))
        elif roll < sos_share + 0.35:
            data = {"payload_version": 1, "id": new_id(), "sender": rng.choice(peers),
                    "recipient": node_id, "direction": "incoming", "status": "delivered",
                    "created_at": _iso(created), "received_at": _iso(created + timedelta(seconds=3))}
            items.append(_item("message", "create", data, node_id, created))
        else:
            data = {"payload_version": 1, "id": new_id(), "sender": node_id,
                    "recipient": rng.choice(peers), "direction": "outgoing", "status": "local",
                    "created_at": _iso(created), "received_at": None,
                    "body": f"simulated message {rng.randrange(10**6)}"}
            if rng.random() < 0.3:
                data["location"] = {"lat": lat, "lon": lon}
            items.append(_item("message", "create", data, node_id, created))
            if rng.random() < 0.5:
                items.append(_item("message", "update", data | {"status": "delivered"},
                                   node_id, created))
    for peer in peers:
        data = {"payload_version": 1, "node_id": peer, "name": f"EcoLink {peer[4:]}",
                "role": "traveller", "status": "online", "battery": rng.randint(20, 100),
                "rssi": rng.randint(-120, -60), "last_seen_at": _iso(now),
                "reported_at": _iso(now), "simulated": False}
        items.append(_item("nodeStatus", "update", data, node_id, now))
    return sorted(items, key=lambda i: i["queued_at"])


def _item(entity: str, op: str, data: dict, node_id: str, queued: datetime) -> dict:
    entity_id = data["node_id"] if entity == "nodeStatus" else data["id"]
    return {"v": 1, "key": f"{entity}:{entity_id}:{op}", "entity": entity, "op": op,
            "node_id": node_id, "queued_at": _iso(queued), "data": data}


# ------------------------------------------------------------------ connections

def sigv4_websocket_path(endpoint: str, region: str, access_key: str, secret_key: str,
                         session_token: str | None, now: datetime | None = None) -> str:
    """Presigned path for MQTT over WebSocket to AWS IoT Core (service "iotdevicegateway").

    The session token is appended after signing, as AWS IoT expects.
    """
    now = now or datetime.now(UTC)
    amz_date, date = now.strftime("%Y%m%dT%H%M%SZ"), now.strftime("%Y%m%d")
    scope = f"{date}/{region}/iotdevicegateway/aws4_request"
    query = ("X-Amz-Algorithm=AWS4-HMAC-SHA256"
             f"&X-Amz-Credential={quote(f'{access_key}/{scope}', safe='')}"
             f"&X-Amz-Date={amz_date}&X-Amz-Expires=86400&X-Amz-SignedHeaders=host")
    canonical = "\n".join(["GET", "/mqtt", query, f"host:{endpoint}\n", "host",
                           hashlib.sha256(b"").hexdigest()])
    to_sign = "\n".join(["AWS4-HMAC-SHA256", amz_date, scope,
                         hashlib.sha256(canonical.encode()).hexdigest()])
    key = f"AWS4{secret_key}".encode()
    for part in (date, region, "iotdevicegateway", "aws4_request"):
        key = hmac.new(key, part.encode(), hashlib.sha256).digest()
    signature = hmac.new(key, to_sign.encode(), hashlib.sha256).hexdigest()
    path = f"/mqtt?{query}&X-Amz-Signature={signature}"
    if session_token:
        path += f"&X-Amz-Security-Token={quote(session_token, safe='')}"
    return path


@dataclass
class Connection:
    client: mqtt.Client
    client_id: str
    host: str
    port: int


def local_connection(host: str, port: int, client_id: str) -> Connection:
    client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id=client_id, clean_session=True)
    return Connection(client, client_id, host, port)


def aws_connection(endpoint: str, region: str, identity_pool_id: str, role_arn: str) -> Connection:
    """Guest login with Cognito's *basic* flow, then MQTT over a SigV4-signed WebSocket.

    Basic flow: GetId -> GetOpenIdToken -> STS AssumeRoleWithWebIdentity. (The enhanced
    flow's session policy allows no AWS IoT actions.) None of these calls need AWS
    credentials, so nothing secret is stored on the phone.
    """
    import boto3  # only needed for AWS mode
    from botocore import UNSIGNED
    from botocore.config import Config

    unsigned = Config(signature_version=UNSIGNED)
    cognito = boto3.client("cognito-identity", region_name=region, config=unsigned)
    identity_id = cognito.get_id(IdentityPoolId=identity_pool_id)["IdentityId"]
    token = cognito.get_open_id_token(IdentityId=identity_id)["Token"]
    creds = boto3.client("sts", region_name=region, config=unsigned).assume_role_with_web_identity(
        RoleArn=role_arn, RoleSessionName="ecolink-phone", WebIdentityToken=token)["Credentials"]
    client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id=identity_id,
                         clean_session=True, transport="websockets")
    client.ws_set_options(path=sigv4_websocket_path(
        endpoint, region, creds["AccessKeyId"], creds["SecretAccessKey"], creds["SessionToken"]))
    client.tls_set()
    return Connection(client, identity_id, endpoint, 443)


# ------------------------------------------------------------------ upload loop

@dataclass
class Record:
    key: str
    item: dict
    attempts: int = 0
    extra_copies: int = 0
    first_sent: float | None = None
    acked: float | None = None
    status: str | None = None
    result: str | None = None
    done: threading.Event = field(default_factory=threading.Event)


def run(items: list[dict], conn: Connection, *, ack_timeout: float, max_attempts: int,
        resend_share: float = 0.0, rng: random.Random | None = None) -> list[Record]:
    """Upload every item and wait for its ack. Returns one Record per item."""
    rng = rng or random.Random()
    records = {item["key"]: Record(item["key"], item) for item in items}
    ready = threading.Event()
    client = conn.client

    def on_connect(client, userdata, flags, reason_code, properties):
        if not reason_code.is_failure:
            client.subscribe(ack_topic(conn.client_id), qos=1)

    def on_message(client, userdata, message):
        ack = json.loads(message.payload)
        record = records.get(ack.get("key"))
        if record and not record.done.is_set():
            record.acked, record.status, record.result = time.monotonic(), ack["status"], ack.get("result")
            record.done.set()

    client.on_connect, client.on_message = on_connect, on_message
    client.on_subscribe = lambda *args: ready.set()
    client.connect(conn.host, conn.port, keepalive=30)
    client.loop_start()
    try:
        if not ready.wait(20):
            raise TimeoutError(f"could not connect and subscribe to {conn.host}:{conn.port}")

        def publish(record: Record) -> None:
            record.attempts += 1
            record.first_sent = record.first_sent or time.monotonic()
            message = record.item | {"sent_at": _iso(datetime.now(UTC)), "attempt": record.attempts}
            client.publish(sync_topic(conn.client_id), json.dumps(message), qos=1)

        pending = list(records.values())
        for record in pending:
            publish(record)
            if rng.random() < resend_share:     # re-sent before the ack arrived
                record.extra_copies += 1
                publish(record)
        while pending:
            deadline = time.monotonic() + ack_timeout
            for record in pending:
                record.done.wait(max(0.0, deadline - time.monotonic()))
            pending = [r for r in pending if not r.done.is_set() and r.attempts < max_attempts]
            for record in pending:
                publish(record)
    finally:
        client.disconnect()
        client.loop_stop()
    return list(records.values())


def write_csv(records: list[Record], path: str) -> None:
    with open(path, "w", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(["key", "attempts", "extra_copies", "status", "result", "ack_latency_s"])
        for r in records:
            latency = None if r.acked is None else round(r.acked - r.first_sent, 4)
            writer.writerow([r.key, r.attempts, r.extra_copies, r.status, r.result, latency])


def main() -> None:
    parser = argparse.ArgumentParser(description="EcoLink phone upload simulator")
    modes = parser.add_subparsers(dest="mode", required=True)
    local = modes.add_parser("local")
    local.add_argument("--host", default="localhost")
    local.add_argument("--port", type=int, default=1883)
    local.add_argument("--client-id", default="sim-phone-01")
    aws = modes.add_parser("aws")
    aws.add_argument("--endpoint", required=True)
    aws.add_argument("--region", required=True)
    aws.add_argument("--identity-pool-id", required=True)
    aws.add_argument("--role-arn", required=True, help="PhoneRoleArn stack output")
    for p in (local, aws):
        p.add_argument("--node-id", default="ECO-51A001")
        p.add_argument("--peers", default="ECO-51A002,ECO-51A003")
        p.add_argument("--items", type=int, default=50)
        p.add_argument("--offline-minutes", type=float, default=30)
        p.add_argument("--sos-share", type=float, default=0.2)
        p.add_argument("--resend-share", type=float, default=0.0)
        p.add_argument("--ack-timeout", type=float, default=10)
        p.add_argument("--max-attempts", type=int, default=3)
        p.add_argument("--seed", type=int)
        p.add_argument("--out", default="phone_sim.csv")
    args = parser.parse_args()

    rng = random.Random(args.seed)
    items = make_items(args.items, args.node_id, args.peers.split(","),
                       timedelta(minutes=args.offline_minutes), args.sos_share, rng)
    conn = (local_connection(args.host, args.port, args.client_id) if args.mode == "local"
            else aws_connection(args.endpoint, args.region, args.identity_pool_id, args.role_arn))
    records = run(items, conn, ack_timeout=args.ack_timeout, max_attempts=args.max_attempts,
                  resend_share=args.resend_share, rng=rng)
    write_csv(records, args.out)
    persisted = sum(r.status == "persisted" for r in records)
    rejected = sum(r.status == "rejected" for r in records)
    print(f"{len(records)} items: {persisted} persisted, {rejected} rejected, "
          f"{len(records) - persisted - rejected} unacknowledged after {args.max_attempts} attempts")
    print(f"results written to {args.out}")


if __name__ == "__main__":
    main()
