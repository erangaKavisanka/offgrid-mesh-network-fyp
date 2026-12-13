"""Ingest logic against a real MySQL-compatible database."""

from decimal import Decimal

from ecolink_cloud.ingest import handle
from conftest import MSG_ID, NOW, SOS_ID, message_upload, sos_upload

CLIENT = "ap-south-1:11111111-2222-3333-4444-555555555555"


def send(store, upload: dict, client=CLIENT, now=NOW):
    return handle(upload | {"client_id": client}, store, now)


def test_message_is_stored_and_acknowledged(store, query):
    reply = send(store, message_upload())
    assert reply["topic"] == f"ecolink/v1/phone/{CLIENT}/acks"
    assert reply["ack"]["status"] == "persisted" and reply["ack"]["result"] == "stored"
    assert reply["ack"]["key"] == f"message:{MSG_ID}:create"
    [row] = query("SELECT * FROM messages")
    assert row["body"] == "Hello" and row["uploaded_by"] == "ECO-1A2B3C"
    assert row["created_at"].isoformat() == "2026-12-13T06:26:40"
    assert row["lat"] == Decimal("6.9000000")
    [receipt] = query("SELECT client_id, result, attempt FROM sync_receipts")
    assert receipt == {"client_id": CLIENT, "result": "stored", "attempt": 1}


def test_resent_message_is_stored_once(store, query):
    send(store, message_upload())
    reply = send(store, message_upload(attempt=2))
    assert reply["ack"]["result"] == "duplicate"
    assert query("SELECT COUNT(*) AS n FROM messages")[0]["n"] == 1
    assert [r["result"] for r in query("SELECT result FROM sync_receipts ORDER BY id")] == [
        "stored", "duplicate"]


def test_sos_status_only_moves_forward_and_closing_is_final(store, query):
    results = [send(store, u)["ack"]["result"] for u in (
        sos_upload("sentToGateway"),
        sos_upload("propagated", node_id="ECO-777777"),         # same SOS from another phone
        sos_upload("acknowledged", "update"),                    # older status: ignored
        sos_upload("resolved", "update"),
        sos_upload("propagated", node_id="ECO-888888"),         # late copy after closing
    )]
    assert results == ["stored", "updated", "unchanged", "updated", "unchanged"]
    [row] = query("SELECT status, first_reported_by, closed_at FROM sos_events")
    assert row["status"] == "resolved" and row["first_reported_by"] == "ECO-1A2B3C"
    assert row["closed_at"] is not None


def test_sos_update_arriving_before_create_is_kept(store, query):
    assert send(store, sos_upload("resolved", "update"))["ack"]["result"] == "stored"
    assert send(store, sos_upload("sentToGateway"))["ack"]["result"] == "unchanged"
    assert query("SELECT status FROM sos_events")[0]["status"] == "resolved"


def test_views(store, query):
    send(store, sos_upload())
    send(store, sos_upload(node_id="ECO-777777"))
    simulated = sos_upload(entity_id="00000000-0000-4000-8000-000000000001")
    simulated["data"] = simulated["data"] | {"simulated": True}
    send(store, simulated)
    send(store, message_upload())
    assert [r["id"] for r in query("SELECT id FROM active_sos")] == [SOS_ID]   # simulated hidden
    [reach] = query("SELECT reporting_phones FROM sos_reach WHERE id = %s", SOS_ID)
    assert reach["reporting_phones"] == 2
    latest = {r["node"]: r["kind"] for r in query("SELECT node, kind FROM latest_positions")}
    assert latest == {"ECO-1A2B3C": "SOS"}              # SOS (06:30) is newer than the message (06:26)
    [m] = query("SELECT sync_delay_s, transit_s FROM sync_metrics WHERE entity = 'message'")
    assert float(m["transit_s"]) == 0.625 and float(m["sync_delay_s"]) == 33 * 60 + 22.125


def test_invalid_upload_is_rejected_and_recorded(store, query):
    upload = message_upload()
    upload["data"] = upload["data"] | {"body": ""}
    reply = send(store, upload)
    assert reply["ack"]["status"] == "rejected" and reply["ack"]["key"] == upload["key"]
    assert "data.body" in reply["ack"]["reason"]
    assert query("SELECT COUNT(*) AS n FROM messages")[0]["n"] == 0
    assert len(query("SELECT id FROM rejected_uploads")) == 1


def test_event_without_client_id_is_ignored(store, query):
    assert handle(message_upload(), store, NOW) is None
    assert query("SELECT COUNT(*) AS n FROM sync_receipts")[0]["n"] == 0


def test_sinhala_text_round_trip(store, query):
    upload = message_upload()
    upload["data"] = upload["data"] | {"body": "ආයුබෝවන්"}
    send(store, upload)
    assert query("SELECT body FROM messages")[0]["body"] == "ආයුබෝවන්"
