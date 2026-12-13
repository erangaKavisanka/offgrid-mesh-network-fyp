import pytest
from pydantic import ValidationError

from ecolink_cloud.contract import UPLOAD, MessageUpload, SosUpload, ack_topic, sync_topic
from conftest import MSG_ID, message_upload, sos_upload


def test_app_shaped_uploads_parse():
    assert isinstance(UPLOAD.validate_python(message_upload()), MessageUpload)
    sos = UPLOAD.validate_python(sos_upload())
    assert isinstance(sos, SosUpload) and sos.data.location.accuracy == 12.5
    assert UPLOAD.validate_python(sos_upload("resolved", "update")).op == "update"


def test_simulated_peer_ids_and_broadcast_are_accepted():
    upload = message_upload()
    upload["data"] = upload["data"] | {"recipient": "BROADCAST", "sender": "SIM-RELAY-B"}
    assert UPLOAD.validate_python(upload).data.recipient == "BROADCAST"


def test_timestamps_are_normalised_to_utc():
    upload = message_upload(queued_at="2026-12-13T11:56:40+05:30")
    assert UPLOAD.validate_python(upload).queued_at.isoformat() == "2026-12-13T06:26:40+00:00"


def test_unknown_fields_are_ignored():
    upload = message_upload(app_version="1.1.0")
    upload["data"] = upload["data"] | {"new_field": True}
    UPLOAD.validate_python(upload)


@pytest.mark.parametrize("change", [
    {"v": 2},
    {"entity": "node"},
    {"key": f"message:{MSG_ID}:update"},          # key must match entity, id and op
    {"entity": "location", "key": f"location:{MSG_ID}:create"},   # data is not a location
    {"node_id": "bad id"},
    {"queued_at": "2026-12-13T06:26:40"},          # no UTC offset
    {"attempt": 0},
])
def test_invalid_uploads_are_rejected(change):
    with pytest.raises(ValidationError):
        UPLOAD.validate_python(message_upload() | change)


@pytest.mark.parametrize("change", [
    {"id": "not-a-uuid"},
    {"body": ""},
    {"body": "x" * 1001},
    {"direction": "sideways"},
    {"location": {"lat": 91, "lon": 80}},
])
def test_invalid_message_data_is_rejected(change):
    upload = message_upload()
    upload["data"] = upload["data"] | change
    with pytest.raises(ValidationError):
        UPLOAD.validate_python(upload)


def test_unknown_sos_status_is_rejected():
    upload = sos_upload()
    upload["data"] = upload["data"] | {"status": "rescued"}
    with pytest.raises(ValidationError):
        UPLOAD.validate_python(upload)


def test_topics():
    assert sync_topic("ap-south-1:abc") == "ecolink/v1/phone/ap-south-1:abc/sync"
    assert ack_topic("ap-south-1:abc") == "ecolink/v1/phone/ap-south-1:abc/acks"
