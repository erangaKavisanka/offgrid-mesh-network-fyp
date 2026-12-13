"""Phone <-> cloud message contract, version 1.

Each EcoLink phone uploads the rows of its local sync queue (see the app's
`SyncItem`) whenever it has Internet access, over MQTT to AWS IoT Core:

    ecolink/v1/phone/<client_id>/sync   phone -> cloud, QoS 1, one sync item per message
    ecolink/v1/phone/<client_id>/acks   cloud -> phone, QoS 1, one ack per sync message

<client_id> is the phone's Amazon Cognito identity ID, which is also its MQTT
client ID; the IAM policy lets a phone use only its own two topics.
Unknown JSON fields are ignored so the app can add fields without breaking the cloud.
"""

from datetime import UTC, datetime
from typing import Annotated, Literal
from uuid import UUID

from pydantic import (
    AfterValidator,
    BaseModel,
    ConfigDict,
    Field,
    TypeAdapter,
    model_validator,
)

TOPIC_ROOT = "ecolink/v1/phone"
BROADCAST = "BROADCAST"
MAX_BODY_CHARS = 1000

# App node IDs look like "ECO-1A2B3C"; simulated ones like "SIM-RELAY-B".
NodeId = Annotated[str, Field(pattern=r"^[A-Za-z0-9_-]{1,32}$")]
SosStatus = Literal["triggered", "failed", "sentToGateway", "acknowledged",
                    "propagated", "resolved", "cancelled"]

# Forward order of the app's SOS lifecycle (same as the app's repository).
SOS_ORDER: dict[str, int] = {"triggered": 0, "failed": 1, "sentToGateway": 2,
                             "acknowledged": 3, "propagated": 4,
                             "resolved": 5, "cancelled": 5}
SOS_CLOSED = {"resolved", "cancelled"}


def _require_utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        raise ValueError("timestamp must include a UTC offset")
    return value.astimezone(UTC)


Timestamp = Annotated[datetime, AfterValidator(_require_utc)]


class Model(BaseModel):
    model_config = ConfigDict(extra="ignore", frozen=True)


class Location(Model):
    lat: float = Field(ge=-90, le=90)
    lon: float = Field(ge=-180, le=180)
    accuracy: float | None = Field(default=None, ge=0)


MessageStatus = Literal["local", "queued", "sentToGateway", "delivered", "failed"]

# Forward order of the app's message lifecycle for merging uploads. A retry can move a
# failed message back to "queued" on the phone, but the cloud only needs the furthest point;
# "delivered" is final.
MESSAGE_ORDER: dict[str, int] = {"local": 0, "queued": 1, "sentToGateway": 2, "failed": 2,
                                 "delivered": 3}


class MessageData(Model):
    """The app's message payload. A received message carries metadata only (no body)."""
    id: UUID
    sender: NodeId
    recipient: NodeId
    direction: Literal["outgoing", "incoming"]
    status: MessageStatus | None = None
    created_at: Timestamp | None = None
    received_at: Timestamp | None = None
    body: str | None = Field(default=None, min_length=1, max_length=MAX_BODY_CHARS)
    location: Location | None = None


class SosData(Model):
    """The app's SOS payload. created_at is null when the sender's clock was not trusted."""
    id: UUID
    source: NodeId
    status: SosStatus
    created_at: Timestamp | None = None
    received_at: Timestamp | None = None
    location: Location | None = None
    note: str | None = Field(default=None, max_length=500)
    simulated: bool = False


class LocationData(Model):
    """A position the phone saved for itself."""
    id: UUID
    lat: float = Field(ge=-90, le=90)
    lon: float = Field(ge=-180, le=180)
    accuracy: float | None = Field(default=None, ge=0)
    altitude: float | None = None
    recorded_at: Timestamp


class NodeStatusData(Model):
    """The latest the phone knows about one node (its own gateway or one heard over radio)."""
    node_id: NodeId
    name: str | None = Field(default=None, max_length=100)
    role: Literal["gateway", "relay", "traveller"] | None = None
    status: str | None = Field(default=None, max_length=32)
    battery: int | None = Field(default=None, ge=0, le=100)
    rssi: int | None = Field(default=None, ge=-150, le=0)
    last_seen_at: Timestamp | None = None
    reported_at: Timestamp
    simulated: bool = False

    @property
    def id(self) -> str:   # the node ID is this entity's ID in the sync key
        return self.node_id


class UploadBase(Model):
    v: Literal[1]
    key: str = Field(max_length=120)    # the app's SyncItem.idempotencyKey
    node_id: NodeId                     # the uploading phone's node ID
    queued_at: Timestamp                # when the phone first queued it (phone clock; kept on re-queue)
    sent_at: Timestamp                  # this publish (phone clock)
    attempt: int = Field(default=1, ge=1, le=10_000)

    @model_validator(mode="after")
    def _key_matches(self) -> "UploadBase":
        expected = f"{self.entity}:{self.data.id}:{self.op}"
        if self.key != expected:
            raise ValueError(f"key must be {expected!r}")
        return self


class MessageUpload(UploadBase):
    entity: Literal["message"]
    op: Literal["create", "update"]
    data: MessageData


class SosUpload(UploadBase):
    entity: Literal["sosEvent"]
    op: Literal["create", "update"]
    data: SosData


class LocationUpload(UploadBase):
    entity: Literal["location"]
    op: Literal["create"]
    data: LocationData


class NodeStatusUpload(UploadBase):
    entity: Literal["nodeStatus"]
    op: Literal["update"]
    data: NodeStatusData


Upload = Annotated[MessageUpload | SosUpload | LocationUpload | NodeStatusUpload,
                   Field(discriminator="entity")]
UPLOAD = TypeAdapter(Upload)

Result = Literal["stored", "duplicate", "updated", "unchanged"]


class Ack(Model):
    v: Literal[1] = 1
    key: str | None                     # None only if a rejected upload had no readable key
    status: Literal["persisted", "rejected"]
    result: Result | None = None        # what the database did, for persisted acks
    at: datetime                        # cloud time
    reason: str | None = None


def sync_topic(client_id: str) -> str:
    return f"{TOPIC_ROOT}/{client_id}/sync"


def ack_topic(client_id: str) -> str:
    return f"{TOPIC_ROOT}/{client_id}/acks"
