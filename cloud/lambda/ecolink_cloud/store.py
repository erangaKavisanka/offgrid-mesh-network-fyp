"""MySQL persistence. Each public method is one transaction, committed before it returns."""

from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime

import pymysql
from pymysql.constants import ER

from .contract import (
    MESSAGE_ORDER,
    SOS_CLOSED,
    SOS_ORDER,
    LocationUpload,
    MessageUpload,
    NodeStatusUpload,
    Result,
    SosUpload,
)

MAX_REJECTED_PAYLOAD = 4096


def _db_time(value: datetime | None) -> datetime | None:
    """Aware UTC datetime -> naive UTC, which is what the DATETIME columns hold."""
    return None if value is None else value.replace(tzinfo=None)


class Store:
    def __init__(self, **connect_args) -> None:
        self._connect_args = connect_args | {
            "init_command": "SET time_zone = '+00:00'",
            "charset": "utf8mb4",
            "autocommit": False,
        }
        self._conn: pymysql.Connection | None = None

    def close(self) -> None:
        if self._conn is not None:
            self._conn.close()
            self._conn = None

    def _connection(self) -> pymysql.Connection:
        if self._conn is not None:
            try:
                self._conn.ping()
                return self._conn
            except pymysql.Error:
                self._conn = None  # lost (e.g. database restart): open a new one
        self._conn = pymysql.connect(**self._connect_args)
        return self._conn

    @contextmanager
    def _transaction(self) -> Iterator[pymysql.cursors.Cursor]:
        conn = self._connection()
        try:
            with conn.cursor() as cur:
                yield cur
            conn.commit()
        except BaseException:
            conn.rollback()
            raise

    # ------------------------------------------------------------------ uploads

    def save(self, upload: MessageUpload | SosUpload | LocationUpload | NodeStatusUpload,
             client_id: str, now: datetime) -> Result:
        """Store one upload and record its receipt, in one transaction."""
        with self._transaction() as cur:
            match upload:
                case MessageUpload():
                    result = self._save_message(cur, upload, now)
                case SosUpload():
                    result = self._save_sos(cur, upload, now)
                case LocationUpload():
                    result = self._save_location(cur, upload, now)
                case NodeStatusUpload():
                    result = self._save_node_status(cur, upload, now)
            cur.execute(
                "INSERT INTO sync_receipts (sync_key, entity, entity_id, op, client_id, node_id,"
                " attempt, queued_at, sent_at, received_at, result)"
                " VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)",
                (upload.key, upload.entity, str(upload.data.id), upload.op, client_id,
                 upload.node_id, upload.attempt, _db_time(upload.queued_at),
                 _db_time(upload.sent_at), _db_time(now), result),
            )
        return result

    @staticmethod
    def _save_message(cur, upload: MessageUpload, now: datetime) -> Result:
        """Insert, or merge into the existing row: fill what is missing, move status forward.

        The sender's phone supplies body, location and delivery status; the receiver's phone
        supplies only when it arrived. Either may reach the cloud first.
        """
        m = upload.data
        outgoing = m.direction == "outgoing"
        status = m.status if outgoing else None
        received_at = _db_time(m.received_at) if not outgoing else None
        cur.execute("SELECT body, status, created_at, received_at, lat FROM messages"
                    " WHERE id = %s FOR UPDATE", (str(m.id),))
        row = cur.fetchone()
        if row is None:
            cur.execute(
                "INSERT INTO messages (id, sender, recipient, body, status, created_at, received_at,"
                " lat, lon, uploaded_by, first_received_at, updated_at)"
                " VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)",
                (str(m.id), m.sender, m.recipient, m.body, status, _db_time(m.created_at),
                 received_at, m.location.lat if m.location else None,
                 m.location.lon if m.location else None, upload.node_id, _db_time(now), _db_time(now)),
            )
            return "stored"

        old_body, old_status, old_created, old_received, old_lat = row
        changes: dict[str, object] = {}
        if old_body is None and m.body:
            changes["body"] = m.body
        if old_created is None and m.created_at:
            changes["created_at"] = _db_time(m.created_at)
        if old_received is None and received_at:
            changes["received_at"] = received_at
        if old_lat is None and m.location:
            changes |= {"lat": m.location.lat, "lon": m.location.lon}
        if status and status != old_status and old_status != "delivered" and (
                old_status is None or MESSAGE_ORDER[status] >= MESSAGE_ORDER[old_status]):
            changes["status"] = status
        if not changes:
            return "duplicate" if upload.op == "create" else "unchanged"
        changes["updated_at"] = _db_time(now)
        assignments = ", ".join(f"{column} = %s" for column in changes)
        cur.execute(f"UPDATE messages SET {assignments} WHERE id = %s", (*changes.values(), str(m.id)))
        return "updated"

    @staticmethod
    def _save_sos(cur, upload: SosUpload, now: datetime) -> Result:
        """Insert a new SOS, or move an existing one forward. Never moves backwards."""
        s = upload.data
        loc = s.location
        cur.execute("SELECT status, created_at FROM sos_events WHERE id = %s FOR UPDATE", (str(s.id),))
        row = cur.fetchone()
        if row is None:
            closed = _db_time(now) if s.status in SOS_CLOSED else None
            cur.execute(
                "INSERT INTO sos_events (id, source, status, created_at, lat, lon, accuracy_m,"
                " note, simulated, first_reported_by, first_received_at, status_updated_at, closed_at)"
                " VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)",
                (str(s.id), s.source, s.status, _db_time(s.created_at),
                 loc.lat if loc else None, loc.lon if loc else None, loc.accuracy if loc else None,
                 s.note, s.simulated, upload.node_id, _db_time(now), _db_time(now), closed),
            )
            return "stored"

        current, created = row
        result: Result = "unchanged"
        if created is None and s.created_at is not None:   # a later copy knows the real time
            cur.execute("UPDATE sos_events SET created_at = %s WHERE id = %s",
                        (_db_time(s.created_at), str(s.id)))
            result = "updated"
        if current not in SOS_CLOSED and SOS_ORDER[s.status] > SOS_ORDER[current]:
            closed = _db_time(now) if s.status in SOS_CLOSED else None
            cur.execute("UPDATE sos_events SET status = %s, status_updated_at = %s, closed_at = %s"
                        " WHERE id = %s", (s.status, _db_time(now), closed, str(s.id)))
            result = "updated"
        return result

    @staticmethod
    def _save_location(cur, upload: LocationUpload, now: datetime) -> Result:
        loc = upload.data
        try:
            cur.execute(
                "INSERT INTO locations (id, node_id, lat, lon, accuracy_m, altitude_m, recorded_at,"
                " first_received_at) VALUES (%s, %s, %s, %s, %s, %s, %s, %s)",
                (str(loc.id), upload.node_id, loc.lat, loc.lon, loc.accuracy, loc.altitude,
                 _db_time(loc.recorded_at), _db_time(now)),
            )
        except pymysql.IntegrityError as error:
            if error.args[0] != ER.DUP_ENTRY:
                raise
            return "duplicate"
        return "stored"

    @staticmethod
    def _save_node_status(cur, upload: NodeStatusUpload, now: datetime) -> Result:
        """Keep the newest report per node (by the reporting phone's reported_at)."""
        n = upload.data
        values = (n.name, n.role, n.status, n.battery, n.rssi, _db_time(n.last_seen_at),
                  _db_time(n.reported_at), upload.node_id, n.simulated, _db_time(now))
        cur.execute("SELECT reported_at FROM node_status WHERE node_id = %s FOR UPDATE", (n.node_id,))
        row = cur.fetchone()
        if row is None:
            cur.execute(
                "INSERT INTO node_status (node_id, name, role, status, battery, rssi, last_seen_at,"
                " reported_at, reported_by, simulated, updated_at)"
                " VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)", (n.node_id, *values))
            return "stored"
        if _db_time(n.reported_at) <= row[0]:
            return "unchanged"
        cur.execute(
            "UPDATE node_status SET name = %s, role = %s, status = %s, battery = %s, rssi = %s,"
            " last_seen_at = %s, reported_at = %s, reported_by = %s, simulated = %s, updated_at = %s"
            " WHERE node_id = %s", (*values, n.node_id))
        return "updated"

    def save_rejected(self, client_id: str, reason: str, payload: str, now: datetime) -> None:
        with self._transaction() as cur:
            cur.execute(
                "INSERT INTO rejected_uploads (client_id, received_at, reason, payload)"
                " VALUES (%s, %s, %s, %s)",
                (client_id, _db_time(now), reason[:500], payload[:MAX_REJECTED_PAYLOAD]),
            )
