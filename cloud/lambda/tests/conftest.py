"""Shared fixtures.

Database and broker tests need real servers and are skipped unless these are set:
    ECOLINK_TEST_DB    host:port:user:password   (a user allowed to create databases)
    ECOLINK_TEST_MQTT  host:port                 (a plain, unauthenticated local broker)
"""

import json
import os
import uuid
from datetime import UTC, datetime
from pathlib import Path

import pymysql
import pytest

from ecolink_cloud.store import Store

SCHEMA = Path(__file__).parents[2] / "mysql" / "schema.sql"
NOW = datetime(2026, 12, 13, 7, 0, 2, 125000, tzinfo=UTC)
MSG_ID = "3f9c2b7e-1d2a-4c3b-9e8f-0a1b2c3d4e5f"
SOS_ID = "7b2e9d40-5c1a-4f6e-8a3b-2c4d6e8f0a1b"


@pytest.fixture
def db():
    value = os.environ.get("ECOLINK_TEST_DB")
    if not value:
        pytest.skip("ECOLINK_TEST_DB not set")
    host, port, user, password = value.split(":", 3)
    settings = {"host": host, "port": int(port), "user": user, "password": password}
    name = f"ecolink_test_{uuid.uuid4().hex[:8]}"
    admin = pymysql.connect(**settings, autocommit=True,
                            client_flag=pymysql.constants.CLIENT.MULTI_STATEMENTS)
    with admin.cursor() as cur:
        cur.execute(f"CREATE DATABASE {name}")
        cur.execute(f"USE {name}")
        cur.execute(SCHEMA.read_text())
        while cur.nextset():
            pass
    try:
        yield settings | {"database": name}
    finally:
        with admin.cursor() as cur:
            cur.execute(f"DROP DATABASE {name}")
        admin.close()


@pytest.fixture
def store(db):
    s = Store(**db)
    yield s
    s.close()


@pytest.fixture
def query(db):
    def run(sql: str, *args):
        conn = pymysql.connect(**db, cursorclass=pymysql.cursors.DictCursor)
        try:
            with conn.cursor() as cur:
                cur.execute(sql, args)
                return cur.fetchall()
        finally:
            conn.close()
    return run


@pytest.fixture
def mqtt_broker():
    value = os.environ.get("ECOLINK_TEST_MQTT")
    if not value:
        pytest.skip("ECOLINK_TEST_MQTT not set")
    host, port = value.split(":")
    return host, int(port)


def message_upload(entity_id=MSG_ID, **overrides) -> dict:
    data = {"payload_version": 1, "id": entity_id, "sender": "ECO-1A2B3C",
            "recipient": "ECO-4D5E6F", "direction": "outgoing", "status": "local",
            "created_at": "2026-12-13T06:26:40.000Z", "received_at": None, "body": "Hello",
            "location": {"lat": 6.9, "lon": 80.8}}
    upload = {"v": 1, "key": f"message:{entity_id}:create", "entity": "message", "op": "create",
              "node_id": "ECO-1A2B3C", "queued_at": "2026-12-13T06:26:40.000Z",
              "sent_at": "2026-12-13T07:00:01.500Z", "attempt": 1, "data": data}
    return upload | overrides


def app_examples() -> dict[str, dict]:
    """The nine real uploads captured from the app (tests/fixtures/app_payload_examples.json)."""
    return json.loads((Path(__file__).parent / "fixtures" / "app_payload_examples.json").read_text())["examples"]


def sos_upload(status="sentToGateway", op="create", entity_id=SOS_ID, node_id="ECO-1A2B3C",
               **overrides) -> dict:
    data = {"payload_version": 1, "id": entity_id, "source": "ECO-1A2B3C", "status": status,
            "created_at": "2026-12-13T06:30:00.000Z", "received_at": None,
            "location": {"lat": 6.95, "lon": 80.75, "accuracy": 12.5}, "simulated": False}
    upload = {"v": 1, "key": f"sosEvent:{entity_id}:{op}", "entity": "sosEvent", "op": op,
              "node_id": node_id, "queued_at": "2026-12-13T06:30:00.000Z",
              "sent_at": "2026-12-13T07:00:01.000Z", "attempt": 1, "data": data}
    return upload | overrides
