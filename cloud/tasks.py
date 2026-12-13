"""Rebuild and check the EcoLink cloud with one command each time.

    python tasks.py local up        start MySQL, Grafana, Mosquitto and the local runner (Docker)
    python tasks.py local check     simulate two phones and verify every upload is stored once
    python tasks.py local reset     stop everything and DELETE the local data (asks first)

    python tasks.py aws deploy      create or update everything on AWS (cdk deploy)
    python tasks.py aws outputs     print the four values the app needs (--dart-define line)
    python tasks.py aws check       simulate a phone against AWS and verify every upload is persisted
    python tasks.py aws destroy     delete the AWS stack (the data volume is kept; asks first)

Run from the cloud/ folder after `pip install -e "lambda[local]"`.
The checks use synthetic data: never report their numbers as experimental results.
"""

import argparse
import random
import secrets
import shutil
import subprocess
import sys
import time
from datetime import timedelta
from pathlib import Path

CLOUD_DIR = Path(__file__).resolve().parent
ENV_FILE = CLOUD_DIR / ".env"
STACK = "EcoLinkCloud"
PASSWORD_KEYS = ["MYSQL_ROOT_PASSWORD", "INGEST_DB_PASSWORD", "GRAFANA_DB_PASSWORD",
                 "GRAFANA_ADMIN_PASSWORD"]

sys.path.insert(0, str(CLOUD_DIR / "lambda"))


def run(*command: str, cwd: Path = CLOUD_DIR) -> None:
    print("$", " ".join(command))
    subprocess.run(command, cwd=cwd, check=True)


def confirm(question: str, assume_yes: bool) -> bool:
    return assume_yes or input(f"{question} [y/N] ").strip().lower() == "y"


def read_env(path: Path = ENV_FILE) -> dict[str, str]:
    if not path.exists():
        return {}
    pairs = (line.split("=", 1) for line in path.read_text().splitlines()
             if "=" in line and not line.lstrip().startswith("#"))
    return {key.strip(): value.strip() for key, value in pairs}


def ensure_env(path: Path = ENV_FILE) -> dict[str, str]:
    """Create .env with random passwords on first use; never overwrite existing values."""
    env = read_env(path)
    missing = [key for key in PASSWORD_KEYS if not env.get(key)]
    if missing:
        env |= {key: secrets.token_hex(16) for key in missing}
        path.write_text("".join(f"{key}={value}\n" for key, value in env.items()))
        path.chmod(0o600)
        print(f"wrote {path.name} with new passwords for: {', '.join(missing)}")
    return env


# ------------------------------------------------------------------ verification

def simulate_and_verify(conn_factory, *, phones: int, items: int, query=None) -> bool:
    """Upload a fresh batch from each simulated phone, then check what came back.

    conn_factory(n) returns a phone_sim.Connection for phone n. query(sql, ids) returns a count,
    or is None when the database cannot be reached (AWS), in which case only acks are checked.
    """
    from ecolink_cloud import phone_sim

    rng = random.Random()
    peers = [f"ECO-{rng.getrandbits(24):06X}" for _ in range(phones)]
    all_ok = True
    for n, node in enumerate(peers):
        batch = phone_sim.make_items(items, node, [p for p in peers if p != node] or ["ECO-000001"],
                                     timedelta(minutes=30), 0.2, rng)
        records = phone_sim.run(batch, conn_factory(n), ack_timeout=15, max_attempts=3,
                                resend_share=0.2, rng=rng)
        persisted = sum(r.status == "persisted" for r in records)
        print(f"phone {node}: {persisted}/{len(records)} uploads persisted "
              f"({sum(r.extra_copies for r in records)} deliberate re-sends)")
        all_ok &= persisted == len(records)

        if query is not None:
            ids = {entity: sorted({item["data"].get("id") or item["data"].get("node_id")
                                   for item in batch if item["entity"] == entity})
                   for entity in ("message", "sosEvent", "location", "nodeStatus")}
            tables = {"message": ("messages", "id"), "sosEvent": ("sos_events", "id"),
                      "location": ("locations", "id"), "nodeStatus": ("node_status", "node_id")}
            parts, ok = [], True
            for entity, wanted in ids.items():
                table, column = tables[entity]
                found = query(f"SELECT COUNT(*) FROM {table} WHERE {column} IN %s", wanted)
                parts.append(f"{found}/{len(wanted)} {table}")
                ok &= found == len(wanted)
            print(f"  database: {', '.join(parts)}; one row each: {'yes' if ok else 'NO'}")
            all_ok &= ok
    print("CHECK PASSED" if all_ok else "CHECK FAILED")
    return all_ok


def mysql_counter(host: str, port: int, user: str, password: str):
    import pymysql

    def query(sql: str, ids: list[str]) -> int:
        if not ids:
            return 0
        conn = pymysql.connect(host=host, port=port, user=user, password=password,
                               database="ecolink")
        try:
            with conn.cursor() as cur:
                cur.execute(sql, (ids,))
                return cur.fetchone()[0]
        finally:
            conn.close()
    return query


def wait_for_mysql(host: str, port: int, password: str, timeout: float = 180) -> None:
    import pymysql

    deadline = time.monotonic() + timeout
    while True:
        try:
            pymysql.connect(host=host, port=port, user="root", password=password,
                            database="ecolink").close()
            return
        except pymysql.Error:
            if time.monotonic() > deadline:
                raise TimeoutError("MySQL did not become ready; see `docker compose logs mysql`")
            time.sleep(3)


# ------------------------------------------------------------------ local

def local_up(args) -> None:
    env = ensure_env()
    run("docker", "compose", "--profile", "local", "up", "-d", "--build")
    print("waiting for MySQL ...")
    wait_for_mysql("127.0.0.1", 3306, env["MYSQL_ROOT_PASSWORD"])
    print("ready. Grafana: http://localhost:3000  (user admin, password GRAFANA_ADMIN_PASSWORD in .env)")


def checked(check) -> None:
    """Run a check; exit 0 if it passed, 1 if not, with a plain message if a service is unreachable."""
    try:
        ok = check()
    except (OSError, TimeoutError) as error:
        print(f"CHECK FAILED: could not reach the cloud ({error}).")
        ok = False
    sys.exit(0 if ok else 1)


def local_check(args) -> None:
    from ecolink_cloud import phone_sim

    env = read_env()
    password = args.db_password or env.get("MYSQL_ROOT_PASSWORD")
    if not password:
        sys.exit("no MySQL password: run `python tasks.py local up` first")
    query = mysql_counter(args.db_host, args.db_port, args.db_user, password)
    checked(lambda: simulate_and_verify(
        lambda n: phone_sim.local_connection(args.mqtt_host, args.mqtt_port,
                                             f"check-phone-{n}-{secrets.token_hex(3)}"),
        phones=args.phones, items=args.items, query=query))


def local_reset(args) -> None:
    if confirm("Stop the local stack and DELETE all local MySQL and Grafana data?", args.yes):
        run("docker", "compose", "--profile", "local", "down", "-v")


# ------------------------------------------------------------------ AWS

def stack_outputs(cloudformation, stack: str = STACK) -> dict[str, str]:
    described = cloudformation.describe_stacks(StackName=stack)["Stacks"][0]
    return {o["OutputKey"]: o["OutputValue"] for o in described.get("Outputs", [])}


def app_settings(outputs: dict[str, str], endpoint: str) -> dict[str, str]:
    return {"ECOLINK_AWS_REGION": outputs["Region"], "ECOLINK_IOT_ENDPOINT": endpoint,
            "ECOLINK_IDENTITY_POOL_ID": outputs["IdentityPoolId"],
            "ECOLINK_PHONE_ROLE_ARN": outputs["PhoneRoleArn"]}


def aws_settings() -> tuple[dict[str, str], dict[str, str]]:
    import boto3

    outputs = stack_outputs(boto3.client("cloudformation"))
    endpoint = boto3.client("iot", region_name=outputs["Region"]).describe_endpoint(
        endpointType="iot:Data-ATS")["endpointAddress"]
    return outputs, app_settings(outputs, endpoint)


def aws_deploy(args) -> None:
    if not shutil.which("cdk"):
        sys.exit("AWS CDK CLI not found: npm install -g aws-cdk")
    run("cdk", "deploy", STACK, cwd=CLOUD_DIR / "infra")
    print("\nThe host needs a few minutes to start MySQL and Grafana. Then: python tasks.py aws check")


def aws_outputs(args) -> None:
    outputs, settings = aws_settings()
    print("App settings (flutter run ...):")
    print(" ".join(f"--dart-define={key}={value}" for key, value in settings.items()))
    print(f"\nGrafana tunnel:  {outputs['GrafanaTunnel']}")
    print(f"Deploy host code: {outputs['UpdateCommand']}")


def aws_check(args) -> None:
    from ecolink_cloud import phone_sim

    _, s = aws_settings()
    checked(lambda: simulate_and_verify(
        lambda n: phone_sim.aws_connection(s["ECOLINK_IOT_ENDPOINT"], s["ECOLINK_AWS_REGION"],
                                           s["ECOLINK_IDENTITY_POOL_ID"], s["ECOLINK_PHONE_ROLE_ARN"]),
        phones=args.phones, items=args.items))


def aws_destroy(args) -> None:
    if confirm(f"Delete the AWS stack {STACK}? (the data volume is kept)", args.yes):
        run("cdk", "destroy", STACK, "--force", cwd=CLOUD_DIR / "infra")
        print("Data volume kept: export your data, then delete it in the EC2 console (DataVolumeId).")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    where = parser.add_subparsers(dest="where", required=True)

    local = where.add_parser("local").add_subparsers(dest="command", required=True)
    local.add_parser("up").set_defaults(run=local_up)
    check = local.add_parser("check")
    check.add_argument("--phones", type=int, default=2)
    check.add_argument("--items", type=int, default=40)
    check.add_argument("--mqtt-host", default="127.0.0.1")
    check.add_argument("--mqtt-port", type=int, default=1883)
    check.add_argument("--db-host", default="127.0.0.1")
    check.add_argument("--db-port", type=int, default=3306)
    check.add_argument("--db-user", default="root")
    check.add_argument("--db-password", help="default: MYSQL_ROOT_PASSWORD from .env")
    check.set_defaults(run=local_check)
    reset = local.add_parser("reset")
    reset.add_argument("--yes", action="store_true")
    reset.set_defaults(run=local_reset)

    aws = where.add_parser("aws").add_subparsers(dest="command", required=True)
    aws.add_parser("deploy").set_defaults(run=aws_deploy)
    aws.add_parser("outputs").set_defaults(run=aws_outputs)
    aws_check_parser = aws.add_parser("check")
    aws_check_parser.add_argument("--phones", type=int, default=1)
    aws_check_parser.add_argument("--items", type=int, default=20)
    aws_check_parser.set_defaults(run=aws_check)
    destroy = aws.add_parser("destroy")
    destroy.add_argument("--yes", action="store_true")
    destroy.set_defaults(run=aws_destroy)

    args = parser.parse_args()
    args.run(args)


if __name__ == "__main__":
    main()
