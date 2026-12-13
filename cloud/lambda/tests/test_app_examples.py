"""The cloud against the exact uploads the app produces (captured from its real code paths)."""

import copy

import pytest

from ecolink_cloud.contract import UPLOAD
from ecolink_cloud.ingest import handle
from conftest import NOW, app_examples

CLIENT = "ap-south-1:11111111-2222-3333-4444-555555555555"
EXAMPLES = app_examples()


def send(store, upload, client=CLIENT):
    return handle(copy.deepcopy(upload) | {"client_id": client}, store, NOW)["ack"]


@pytest.mark.parametrize("name", sorted(EXAMPLES))
def test_every_app_upload_is_valid(name):
    UPLOAD.validate_python(EXAMPLES[name])


def test_every_app_upload_is_persisted(store, query):
    acks = {name: send(store, upload) for name, upload in EXAMPLES.items()}
    assert {a["status"] for a in acks.values()} == {"persisted"}
    assert acks["message_delivery_update"]["result"] == "updated"    # same message, now delivered
    assert acks["own_sos_update"]["result"] == "updated"             # same SOS, now resolved
    assert query("SELECT COUNT(*) AS n FROM messages")[0]["n"] == 2
    assert query("SELECT COUNT(*) AS n FROM sos_events")[0]["n"] == 3
    assert query("SELECT COUNT(*) AS n FROM locations")[0]["n"] == 1
    assert query("SELECT COUNT(*) AS n FROM sync_receipts")[0]["n"] == 9
    assert query("SELECT COUNT(*) AS n FROM rejected_uploads")[0]["n"] == 0

    [sent] = query("SELECT body, status FROM messages WHERE id = %s",
                   EXAMPLES["outgoing_message"]["data"]["id"])
    assert sent == {"body": "Reached the camp. All safe.", "status": "delivered"}
    [received] = query("SELECT body, status, received_at FROM messages WHERE id = %s",
                       EXAMPLES["received_message"]["data"]["id"])
    assert received["body"] is None and received["status"] is None and received["received_at"]
    [clockless] = query("SELECT created_at FROM sos_events WHERE id = %s",
                        EXAMPLES["remote_sos_null_created_at"]["data"]["id"])
    assert clockless["created_at"] is None
    [node] = query("SELECT role, battery, rssi, reported_by FROM node_status")
    assert node == {"role": "traveller", "battery": 64, "rssi": -92, "reported_by": "ECO-1A2B3C"}


def test_received_copy_and_sent_copy_of_one_message_merge(store, query):
    """The receiver's metadata-only upload can reach the cloud before the sender's."""
    sent = EXAMPLES["outgoing_message"]
    received = copy.deepcopy(EXAMPLES["received_message"])
    received["key"] = sent["key"]
    received["data"] = received["data"] | {"id": sent["data"]["id"], "sender": "ECO-1A2B3C",
                                           "recipient": "ECO-4D5E6F"}
    received["node_id"] = "ECO-4D5E6F"
    assert send(store, received)["result"] == "stored"
    assert send(store, sent)["result"] == "updated"            # body, status, location filled in
    assert send(store, sent)["result"] == "duplicate"
    [row] = query("SELECT body, status, received_at, lat, uploaded_by FROM messages")
    assert row["body"] == "Reached the camp. All safe." and row["status"] == "local"
    assert row["received_at"] is not None and row["lat"] is not None
    assert row["uploaded_by"] == "ECO-4D5E6F"


def test_message_status_is_final_once_delivered(store, query):
    send(store, EXAMPLES["outgoing_message"])
    send(store, EXAMPLES["message_delivery_update"])
    stale = copy.deepcopy(EXAMPLES["message_delivery_update"])
    stale["data"]["status"] = "failed"                            # an older snapshot arriving late
    assert send(store, stale)["result"] == "unchanged"
    assert query("SELECT status FROM messages")[0]["status"] == "delivered"


def test_sos_without_time_gets_it_from_a_later_copy(store, query):
    clockless = EXAMPLES["remote_sos_null_created_at"]
    send(store, clockless)
    timed = copy.deepcopy(clockless)
    timed["data"]["created_at"] = "2026-12-13T12:30:00Z"
    timed["node_id"] = "ECO-777777"
    assert send(store, timed)["result"] == "updated"
    assert str(query("SELECT created_at FROM sos_events")[0]["created_at"]) == "2026-12-13 12:30:00"
    assert query("SELECT COUNT(*) AS n FROM active_sos")[0]["n"] == 1


def test_node_status_keeps_the_newest_report(store, query):
    newer = EXAMPLES["node_status"]
    older = copy.deepcopy(newer)
    older["data"] = older["data"] | {"battery": 99, "reported_at": "2026-12-13T12:00:00Z"}
    assert send(store, newer)["result"] == "stored"
    assert send(store, older)["result"] == "unchanged"
    later = copy.deepcopy(newer)
    later["data"] = later["data"] | {"battery": 60, "reported_at": "2026-12-13T13:00:00Z"}
    assert send(store, later)["result"] == "updated"
    assert query("SELECT battery FROM node_status")[0]["battery"] == 60


def test_location_is_stored_once_and_appears_in_positions(store, query):
    loc = EXAMPLES["saved_location"]
    assert send(store, loc)["result"] == "stored"
    assert send(store, loc)["result"] == "duplicate"
    assert query("SELECT kind FROM latest_positions WHERE node = 'ECO-1A2B3C'")[0]["kind"] == "location"


def test_sync_delay_is_reported_for_creates_only(store, query):
    send(store, EXAMPLES["node_status"])
    send(store, EXAMPLES["saved_location"])
    rows = {r["entity"]: r["sync_delay_s"] for r in query("SELECT entity, sync_delay_s FROM sync_metrics")}
    assert rows["nodeStatus"] is None and rows["location"] is not None
