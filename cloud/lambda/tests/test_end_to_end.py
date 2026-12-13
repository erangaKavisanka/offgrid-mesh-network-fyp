"""Local runner + broker + database + simulated phone, all running for real (no AWS).

Client IDs are unique per run: persistent sessions left on the broker by earlier
runs would otherwise deliver their queued messages into this test's database.
"""

import random
import threading
import uuid
from datetime import timedelta

import pymysql
import pytest

from ecolink_cloud import phone_sim
from ecolink_cloud.local_runner import build_client
from ecolink_cloud.store import Store


def start_runner(db, broker, store, client_id):
    client = build_client(store, client_id)
    subscribed = threading.Event()
    client.on_subscribe = lambda *args: subscribed.set()
    client.connect(*broker)
    client.loop_start()
    assert subscribed.wait(10)
    return client


@pytest.fixture
def runner(db, mqtt_broker):
    store = Store(**db)
    client = start_runner(db, mqtt_broker, store, f"runner-{uuid.uuid4().hex[:8]}")
    yield mqtt_broker
    client.loop_stop()
    client.disconnect()
    store.close()


def test_offline_phone_drains_queue_with_duplicates(runner, query):
    rng = random.Random(7)
    items = phone_sim.make_items(200, "ECO-51A001", ["ECO-51A002", "ECO-51A003"],
                                 timedelta(minutes=30), 0.2, rng)
    conn = phone_sim.local_connection(*runner, f"phone-{uuid.uuid4().hex[:8]}")
    records = phone_sim.run(items, conn, ack_timeout=5, max_attempts=3, resend_share=0.25, rng=rng)

    assert all(r.status == "persisted" for r in records)

    def unique(entity, field="id"):
        return {i["data"][field] for i in items if i["entity"] == entity}

    assert query("SELECT COUNT(*) AS n FROM messages")[0]["n"] == len(unique("message"))
    assert query("SELECT COUNT(*) AS n FROM sos_events")[0]["n"] == len(unique("sosEvent"))
    assert query("SELECT COUNT(*) AS n FROM locations")[0]["n"] == len(unique("location"))
    assert query("SELECT COUNT(*) AS n FROM node_status")[0]["n"] == len(unique("nodeStatus", "node_id"))
    copies = sum(1 + r.extra_copies for r in records)
    assert query("SELECT COUNT(*) AS n FROM sync_receipts")[0]["n"] == copies
    resolved = {i["data"]["id"] for i in items if i["entity"] == "sosEvent" and i["op"] == "update"}
    assert {r["id"] for r in query("SELECT id FROM sos_events WHERE status = 'resolved'")} == resolved
    delivered = {i["data"]["id"] for i in items if i["entity"] == "message" and i["op"] == "update"}
    assert {r["id"] for r in query("SELECT id FROM messages WHERE status = 'delivered'")} == delivered


def test_upload_is_redelivered_after_database_failure(db, mqtt_broker, query):
    """A database error leaves the message un-PUBACKed, so the broker redelivers it to the
    runner's persistent session after a reconnect, and it is then stored."""

    class FailingOnce(Store):
        failed = False

        def save(self, *args):
            if not self.failed:
                self.failed = True
                raise pymysql.OperationalError(2013, "simulated lost connection")
            return super().save(*args)

    store = FailingOnce(**db)
    runner_id = f"runner-{uuid.uuid4().hex[:8]}"
    client = start_runner(db, mqtt_broker, store, runner_id)
    items = phone_sim.make_items(1, "ECO-51A001", ["ECO-51A002"], timedelta(minutes=1), 0,
                                 random.Random(1))[:1]
    conn = phone_sim.local_connection(*mqtt_broker, f"phone-{uuid.uuid4().hex[:8]}")
    [record] = phone_sim.run(items, conn, ack_timeout=2, max_attempts=1)
    assert record.status is None and store.failed
    client.loop_stop()
    client.disconnect()

    client = start_runner(db, mqtt_broker, store, runner_id)   # same session
    stored = threading.Event()
    for _ in range(50):
        if query("SELECT COUNT(*) AS n FROM sync_receipts")[0]["n"] == 1:
            stored.set()
            break
        stored.wait(0.1)
    client.loop_stop()
    client.disconnect()
    store.close()
    assert stored.is_set(), "upload was not redelivered"
