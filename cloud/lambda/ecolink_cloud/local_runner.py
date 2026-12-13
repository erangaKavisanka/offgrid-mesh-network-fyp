"""Local stand-in for "IoT rule -> ingest Lambda -> ack Lambda", for development and rehearsals.

Subscribes to a local MQTT broker (e.g. Mosquitto), runs the same `ingest.handle`
for every upload, and publishes the ack. Not used on AWS.

Run with:  python -m ecolink_cloud.local_runner   (environment variables as in .env.example)
"""

import json
import logging
import os
from datetime import UTC, datetime

import paho.mqtt.client as mqtt
import pymysql

from .contract import TOPIC_ROOT
from .ingest import handle
from .store import Store

log = logging.getLogger("ecolink.local_runner")


def build_client(store: Store, client_id: str = "ecolink-local-runner") -> mqtt.Client:
    # Persistent session + manual PUBACK, like the AWS path's at-least-once delivery.
    client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id=client_id,
                         clean_session=False, manual_ack=True)

    def on_connect(client, userdata, flags, reason_code, properties):
        if not reason_code.is_failure:
            client.subscribe(f"{TOPIC_ROOT}/+/sync", qos=1)

    def on_message(client, userdata, message):
        client_id = message.topic.split("/")[3]          # same as the rule's topic(4)
        try:
            event = json.loads(message.payload)
        except ValueError:
            event = {"raw": message.payload.decode("utf-8", errors="replace")}
        if not isinstance(event, dict):
            event = {"raw": event}
        try:
            reply = handle(event | {"client_id": client_id}, store, datetime.now(UTC))
        except pymysql.Error:
            log.exception("database error; message left unacknowledged for redelivery")
            return
        if reply is not None:
            client.publish(reply["topic"], json.dumps(reply["ack"]), qos=1)
        client.ack(message.mid, message.qos)

    client.on_connect, client.on_message = on_connect, on_message
    return client


def main() -> None:
    logging.basicConfig(level="INFO", format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    env = os.environ
    store = Store(host=env.get("ECOLINK_DB_HOST", "127.0.0.1"),
                  port=int(env.get("ECOLINK_DB_PORT", "3306")), user=env["ECOLINK_DB_USER"],
                  password=env["ECOLINK_DB_PASSWORD"], database=env.get("ECOLINK_DB_NAME", "ecolink"))
    client = build_client(store)
    client.connect_async(env.get("ECOLINK_MQTT_HOST", "127.0.0.1"),
                         int(env.get("ECOLINK_MQTT_PORT", "1883")))
    try:
        client.loop_forever(retry_first_connection=True)
    finally:
        store.close()


if __name__ == "__main__":
    main()
