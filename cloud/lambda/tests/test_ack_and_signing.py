from datetime import UTC, datetime
from urllib.parse import parse_qs, urlsplit

from botocore.auth import SigV4QueryAuth
from botocore.awsrequest import AWSRequest
from botocore.credentials import Credentials

from ecolink_cloud import ack
from ecolink_cloud.phone_sim import sigv4_websocket_path


def test_ack_lambda_publishes_the_ingest_reply(monkeypatch):
    published = []

    class FakeIotData:
        def publish(self, **kwargs):
            published.append(kwargs)

    monkeypatch.setattr(ack, "_iot_data", lambda: FakeIotData())
    ack.lambda_handler({"responsePayload": {"topic": "ecolink/v1/phone/x/acks",
                                            "ack": {"key": "k", "status": "persisted"}}}, None)
    ack.lambda_handler({"responsePayload": None}, None)          # nothing to answer
    assert published == [{"topic": "ecolink/v1/phone/x/acks", "qos": 1,
                          "payload": b'{"key": "k", "status": "persisted"}'}]


def test_websocket_signature_matches_botocore():
    """Our hand-written SigV4 (mirrored by the app) must equal botocore's for the same input."""
    endpoint, region = "abc123-ats.iot.ap-south-1.amazonaws.com", "ap-south-1"
    request = AWSRequest(method="GET", url=f"https://{endpoint}/mqtt")
    SigV4QueryAuth(Credentials("AKIDEXAMPLE", "secret"), "iotdevicegateway", region,
                   expires=86400).add_auth(request)
    theirs = parse_qs(urlsplit(request.url).query)
    signed_at = datetime.strptime(theirs["X-Amz-Date"][0], "%Y%m%dT%H%M%SZ").replace(tzinfo=UTC)

    ours = parse_qs(urlsplit(sigv4_websocket_path(endpoint, region, "AKIDEXAMPLE", "secret",
                                                  None, signed_at)).query)
    assert ours == theirs


def test_session_token_is_appended_after_signing():
    now = datetime(2026, 12, 13, tzinfo=UTC)
    without = sigv4_websocket_path("h", "r", "AK", "s", None, now)
    with_token = sigv4_websocket_path("h", "r", "AK", "s", "tok/en=", now)
    assert with_token == without + "&X-Amz-Security-Token=tok%2Fen%3D"
