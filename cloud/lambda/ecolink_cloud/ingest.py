"""Ingest Lambda: stores one phone upload in MySQL and returns the ack for the phone.

Invoked by the AWS IoT rule `SELECT *, topic(4) AS client_id FROM 'ecolink/v1/phone/+/sync'`.
IoT invokes it asynchronously; on success Lambda passes the return value to the ack Lambda
(a "success destination"), which publishes it to the phone. So the phone receives
"persisted" only after the database commit.

Database errors are raised, not acked: Lambda retries, and the phone re-sends after its
ack timeout. Re-sending is safe because every write is keyed on the app's IDs.
"""

import json
import os
from datetime import UTC, datetime

from pydantic import ValidationError

from .contract import UPLOAD, Ack, ack_topic
from .store import Store


def _summarise(error: ValidationError) -> str:
    first = error.errors()[0]
    where = ".".join(str(part) for part in first["loc"]) or "message"
    more = f" (+{error.error_count() - 1} more)" if error.error_count() > 1 else ""
    return f"{where}: {first['msg']}{more}"


def handle(event: dict, store: Store, now: datetime) -> dict | None:
    """Process one upload. Returns {"topic": ..., "ack": {...}} to publish, or None."""
    client_id = event.get("client_id")
    if not isinstance(client_id, str) or not client_id:
        return None  # not from the IoT rule; nothing to answer

    message = {k: v for k, v in event.items() if k != "client_id"}
    try:
        upload = UPLOAD.validate_python(message)
    except ValidationError as error:
        reason = _summarise(error)
        store.save_rejected(client_id, reason, json.dumps(message, default=str), now)
        key = message.get("key")
        ack = Ack(key=key if isinstance(key, str) and len(key) <= 120 else None,
                  status="rejected", at=now, reason=reason)
    else:
        result = store.save(upload, client_id, now)
        ack = Ack(key=upload.key, status="persisted", result=result, at=now)
    return {"topic": ack_topic(client_id), "ack": ack.model_dump(mode="json")}


_store: Store | None = None   # reused across warm invocations


def lambda_handler(event: dict, context) -> dict | None:
    global _store
    if _store is None:
        env = os.environ
        _store = Store(host=env["ECOLINK_DB_HOST"], port=int(env.get("ECOLINK_DB_PORT", "3306")),
                       user=env["ECOLINK_DB_USER"], password=env["ECOLINK_DB_PASSWORD"],
                       database=env.get("ECOLINK_DB_NAME", "ecolink"), connect_timeout=5)
    return handle(event, _store, datetime.now(UTC))
