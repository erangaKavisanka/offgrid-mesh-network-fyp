# EcoLink State Machines

The message, SOS, sync-item and connection lifecycles below are **as implemented in the app**
(`Mobile-app`, Nov 2026); the cloud lifecycle is as implemented in `cloud/`. The rule throughout:
a state is entered only on evidence (a durable write, a received packet or ack, or a timer).

## 1. Outgoing message (app)

```mermaid
stateDiagram-v2
    [*] --> local: user sends (row + sync item written in one transaction)
    local --> queued: accepted by the outbound queue
    queued --> sentToGateway: written to the attached node (USB)
    sentToGateway --> delivered: ACK stage "delivered" from the recipient
    sentToGateway --> failed: ERROR from the attached node
    queued --> failed: ERROR / transmit failure
    failed --> queued: user taps Retry (same message ID)
    failed --> delivered: late ACK "delivered"
    delivered --> [*]
```

| State | Evidence | Shown as |
|---|---|---|
| `local` | Saved on this phone | Saved |
| `queued` | Waiting for a connected node; flushed on connect | Queued |
| `sentToGateway` | USB write succeeded (`ACK gateway` confirms acceptance, no separate state) | Sent to gateway |
| `delivered` | The recipient's node confirmed receipt over RF | Delivered |
| `failed` | The attached node reported an error | Failed — Retry |

- `delivered` is never inferred; it needs an ACK whose `source_id` is the recipient.
- A message stays `sentToGateway` if the RF attempts run out without an ACK: it may have arrived
  with only the ACK lost. This is how *unconfirmed* is kept apart from *failed*.
- Incoming messages are stored as `delivered` (they arrived); duplicates are ignored by primary key.
- `local` messages left by a crash are re-queued on start-up.

## 2. SOS event (app)

```mermaid
stateDiagram-v2
    [*] --> triggered: user confirms (GPS captured, UUID assigned, synced)
    triggered --> sentToGateway: written to the attached node
    triggered --> failed: ERROR before acknowledgement
    failed --> sentToGateway: Retry / automatic on reconnect
    sentToGateway --> acknowledged: ACK "gateway"
    acknowledged --> propagated: ACK "propagated" (nodes_reached)
    triggered --> resolved: user resolves
    triggered --> cancelled: user cancels
    sentToGateway --> resolved
    acknowledged --> resolved
    propagated --> resolved
    propagated --> cancelled
    resolved --> [*]
    cancelled --> [*]
```

- Order (only forward): `triggered 0 < failed 1 < sentToGateway 2 < acknowledged 3 < propagated 4
  < resolved = cancelled 5`. Late or duplicate ACKs cannot move it back; closed events never change.
- Resolve/cancel are local and synced to the cloud; **no RF cancel exists in v1** (other phones
  keep showing the alert). The app's SOS screen must not claim that rescuers were contacted.
- SOS events received from other nodes are stored as `propagated` and queued for the cloud.
- Every status change re-queues the SOS for upload (`op: update`, latest snapshot only).

## 3. Cloud sync item (app)

```mermaid
stateDiagram-v2
    [*] --> pending: queued with the entity (same transaction)
    pending --> inProgress: upload started
    inProgress --> synced: ack status "persisted" for this key
    inProgress --> failed: no ack in time / "rejected" / connection lost
    failed --> inProgress: retry after backoff (30 s doubling, 1 h cap) or "Sync now"
    inProgress --> pending: app restarted mid-upload
    synced --> [*]
```

- An item is `synced` only on the cloud's **`persisted`** ack, which is published after the
  database commit — never on MQTT PUBACK (that only means the broker received it).
- Items of one entity upload in order (an update waits for its create). A newer snapshot queued
  during an upload is not overwritten by the older upload's result.
- Re-sending is always safe: the cloud keys every write on the app's IDs.

## 4. Cloud side, per upload

| Upload | Database already has | Result | Ack |
|---|---|---|---|
| message create | nothing | row inserted | `persisted` / `stored` |
| message create | the message | nothing | `persisted` / `duplicate` |
| SOS create or update | nothing | row inserted | `persisted` / `stored` |
| SOS create or update | lower status | status moved forward | `persisted` / `updated` |
| SOS create or update | same or higher status, or closed | nothing | `persisted` / `unchanged` |
| anything invalid | — | stored in `rejected_uploads` | `rejected` + reason |
| (database error) | — | Lambda retries twice; no ack | phone retries later |

Every upload, including duplicates, is recorded in `sync_receipts`.

## 5. Gateway (USB) connection (app)

`TransportConnectionState`: `disconnected → connecting → connected`, or `error`. Only `connected`
allows sending; everything else leaves messages `queued` and SOS events pending. A node becomes
*the gateway* only through a `HELLO` with role `gateway`; `STATUS` cannot promote or demote it.
While the transport is simulated, everything it produces is labelled **SIMULATED** in the UI and
simulated SOS events are flagged in the cloud and hidden from the dashboard.

## 6. Firmware (to be implemented)

Per outgoing packet at the origin node: `accepted` (→ `ACK gateway`) → `transmitted` (attempt n,
logged) → `acknowledged` (RF ACK → `ACK delivered` / `ACK propagated`) or `attempts exhausted`
(logged; nothing more sent to the phone). Every transition is written to the experiment log with
the node's uptime in microseconds.
