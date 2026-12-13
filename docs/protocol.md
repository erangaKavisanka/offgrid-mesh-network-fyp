# EcoLink Communication Protocol — v1

Three links, three formats. The app's side of the USB link is **already implemented**; this
document makes the firmware match it. Executable reference and golden vectors:
`tools/protocol_ref/` (16 tests, `python3 -m unittest`).

| Link | Format | Defined by |
|---|---|---|
| Phone ⇄ attached node (USB serial) | One JSON object per line, ≤ 512 bytes | The app (`lib/core/protocol`) |
| Node ⇄ node (LoRa) | Binary: 32-byte header + payload, ≤ 255 bytes | This document |
| Phone ⇄ cloud (MQTT) | JSON sync items and acks | `cloud/README.md` |

## 1. Identifiers

| Item | Format | Notes |
|---|---|---|
| Node ID | `ECO-XXXXXX` (6 upper-case hex) | Created by the app on first start and kept. On RF it is the 24-bit number `XXXXXX`. `000000` and `FFFFFF` are reserved. Simulator IDs such as `SIM-RELAY-B` never go on air. |
| Broadcast | `BROADCAST` | `FFFFFF` on RF |
| Message / SOS ID | UUID v4 (the app's primary key) | 16 raw bytes on RF. The same ID is the duplicate-detection key everywhere: app database, RF, MySQL. For SOS, `sos_id` = `message_id`. |
| Sequence number | u32 | The app seeds it from the clock; loss accounting only |

Every node has its **own ID** from the last three bytes of its chip's MAC address, in the same
format. A node with a phone attached learns the phone's ID from the `source_id` of the phone's
first line (normally its `HELLO`), stores it in flash, and from then on uses **the phone's ID as
its RF address** (beacons, `last_hop`, delivery). On USB it keeps using its **own ID** as
`source_id` for `HELLO`, `STATUS`, `ACK gateway/propagated` and `ERROR`, because the app drops
any line that claims to come from the phone itself. Serial command `!forget-phone` clears the
stored phone ID.

## 2. USB serial link (phone ⇄ attached node)

### 2.1 Framing

- One message = one line of UTF-8 JSON followed by `\n`; at most 512 bytes of JSON.
- JSON string escaping guarantees no raw newline inside a message.
- **A line that does not start with `{` is device log output** (ESP32 boot text appears on the
  same port): the app logs it for diagnostics and otherwise ignores it.
- A line that starts with `{` but does not parse or validate is dropped and logged (the app
  already does this).

### 2.2 Message envelope (as implemented in the app)

```json
{
  "protocol_version": 1,
  "type": "TEXT",
  "message_id": "3f9c2b7e-1d2a-4c3b-9e8f-0a1b2c3d4e5f",
  "source_id": "ECO-1A2B3C",
  "destination_id": "ECO-4D5E6F",
  "sequence_number": 1765609600,
  "hop_limit": 4,
  "created_at": "2025-12-13T07:06:40.000Z",
  "payload": {"text": "Hello"}
}
```

All nine fields are required; `protocol_version` must be 1. Validation rules are in the app's
`docs/protocol.md` ("Validation performed by the app").

### 2.3 Messages

| Type | Direction | Payload | Firmware behaviour |
|---|---|---|---|
| `TEXT` | phone → node | `text`, optional `location {lat, lon, accuracy?}` | Validate, reply `ACK gateway` (or `ERROR`), transmit on RF |
| `SOS` | phone → node | `sos_id`, optional `location`, optional `note` | Same, with priority; repeat on a schedule |
| `TEXT` / `SOS` | node → phone | Same payloads | Delivered from RF; `source_id` = originating node |
| `HELLO` | phone → node | `name`, `role: "traveller"` | **Sent by the app when it opens the port**, so the node learns the phone's ID (and the time) before any message. Node answers with its own `HELLO` + `STATUS` |
| `HELLO` | node → phone | `name`, `role: "gateway"`, `firmware` | Sent at boot (to `BROADCAST`) and in answer to the phone's `HELLO`. The app trusts gateway-stage ACKs only after this |
| `STATUS` | node → phone | `name`, `role` (`gateway`/`relay`/`traveller`), `online`, optional `battery` (0–100), `rssi` (dBm) | For the attached node (role `gateway`), and for each neighbour heard by its RF beacon (`relay`, or `traveller` if it has a phone; `source_id` = that node's RF address, `rssi` measured; no `name`, so the app keeps the user's names). Omit readings the hardware cannot supply |
| `ACK` | node → phone | `ack_for`, `stage`, optional `nodes_reached` | See below |
| `ERROR` | node → phone | `ref`, `code`, optional `detail` | Codes: `TOO_LONG`, `INVALID_FIELD`, `QUEUE_FULL`, `AIRTIME_LIMIT`, `RADIO_FAULT`, `NO_ROUTE`, `INTERNAL` |

ACK stages (the app's names):

| `stage` | Sent by the attached node when | App result |
|---|---|---|
| `gateway` | It has accepted the TEXT/SOS for RF transmission | Message: no change (already `sentToGateway` when the USB write succeeded); SOS `acknowledged` |
| `delivered` | The destination node's RF `DELIVERED` ACK arrived (TEXT only). **`source_id` must be the destination's node ID**, not the attached node's — the app rejects it otherwise | Message `delivered` |
| `propagated` | At least one node's RF `SOS_RECEIVED` ACK arrived; `nodes_reached` = distinct nodes so far | SOS `propagated` |

`gateway`, `propagated` and `ERROR` must come from the node that announced itself with `HELLO`
(role `gateway`), and every ACK/ERROR must be addressed to the phone's own node ID.
"Delivered" means *the destination node received it*, not that its user has read it.

### 2.4 Limits the app must enforce

- TEXT body at most **160 UTF-8 bytes** (RF limit; about 53 Sinhala or Tamil characters).
  The app currently checks only the 512-byte JSON limit — change listed in
  `app-cloud-uploader-prompt.md`. The firmware also rejects longer text with `ERROR TOO_LONG`.
- SOS note at most 60 UTF-8 bytes.

## 3. RF packet (node ⇄ node)

### 3.1 Header — 32 bytes, little-endian

| Offset | Size | Field | Notes |
|---|---|---|---|
| 0 | 1 | version (high 4 bits) / type (low 4 bits) | type: 1 TEXT, 2 SOS, 3 ACK, 4 BEACON |
| 1 | 1 | flags | bit 0 ACK requested; bit 1 priority; bits 2–3 origin attempt (0–3) |
| 2 | 1 | hop limit: initial (high) / remaining (low) | From the app's `hop_limit`, capped at 15 |
| 3 | 3 | `src` | Origin node |
| 6 | 3 | `dst` | Destination or `FFFFFF` |
| 9 | 3 | `last_hop` | Node that made this transmission |
| 12 | 16 | `msg_id` | The app's UUID |
| 28 | 4 | `seq` | The app's `sequence_number` |

### 3.2 Payloads

| Type | Layout | Max size |
|---|---|---|
| TEXT | `created_at` u32 (Unix s) · flags u8 (bit 0 location) · [location 10] · text (1–160 bytes UTF-8) | 175 |
| SOS | `created_at` u32 · flags u8 (bit 0 location, bit 1 note) · [location 10] · [note ≤ 60 bytes] | 75 |
| ACK | kind u8 (1 `DELIVERED`, 2 `SOS_RECEIVED`) · referenced UUID (16) | 17 |
| BEACON | role u8 (1 relay, 2 traveller = has a phone) · battery u8 (`FF` unknown). Sent every 60 s ± 10 s with hop limit 0 (direct neighbours only) | 2 |

Location block (10 bytes): `lat` i32 and `lon` i32 in degrees × 10⁷, `accuracy` u16 in metres
(`FFFF` = unknown). Largest packet: 32 + 175 = 207 bytes (LoRa limit 255).

Golden TEXT packet ("Hello", ECO-1A2B3C → ECO-4D5E6F, hop limit 3):
`1101333c2b1a6f5e4d3c2b1a3f9c2b7e1d2a4c3b9e8f0a1b2c3d4e5f80103d6980103d690048656c6c6f`

### 3.3 Hop limit

The origin transmits with remaining = initial = hop limit. A relay may rebroadcast only if
remaining > 0, with remaining − 1 and itself as `last_hop`. So the hop limit is the maximum number
of relays, and at any receiver *transmissions undergone* = initial − remaining + 1 (the hop-count
metric, with no extra instrumentation). The app's default is 4.

### 3.4 Forwarding and duplicates (managed flooding)

1. **Forwarding cache** keyed on (`src`, `msg_id`, attempt), about 64 entries for 10 minutes: a
   copy already seen is counted and not forwarded again.
2. **Delivery cache** keyed on (`src`, `msg_id`): if the packet is for this node (or broadcast) and
   new, pass it to the phone; if already delivered, do not pass it again **but still acknowledge**
   (the earlier ACK may have been lost). The app's primary keys are a second line of defence.
3. If not solely for this node and remaining > 0: rebroadcast after a random delay
   (0.5–2 × its airtime), after channel-activity detection; cancel if another node is overheard
   relaying the same packet first — except SOS, which every node rebroadcasts once.

### 3.5 Acknowledgements and retries

- **TEXT:** the destination node sends `ACK DELIVERED` to `src` (flooded the same way). The origin
  node retransmits with the next attempt number if no ACK arrives within a timeout based on
  airtime × hop limit; 3 attempts in total. After that it sends nothing more to the phone: the
  message stays `sentToGateway` — it may have arrived with only the ACKs lost.
- **SOS:** every receiving node sends `ACK SOS_RECEIVED` after a random delay. The origin repeats
  the SOS (3 quick repeats, then every 60 s, up to a limit) regardless of ACKs, because more nodes
  may come into range.
- ACKs are never acknowledged.

### 3.6 Airtime (calculated, BW 125 kHz, CR 4/5, preamble 8, explicit header, CRC on)

| Packet | Bytes | SF7 | SF9 | SF10 | SF12 |
|---|---|---|---|---|---|
| ACK | 49 | 98 ms | 329 ms | 575 ms | 2,302 ms |
| SOS + location | 47 | 92 ms | 308 ms | 575 ms | 2,302 ms |
| TEXT, 20 bytes | 57 | 108 ms | 349 ms | 657 ms | 2,630 ms |
| TEXT, 160 bytes + location | 207 | 328 ms | 1,046 ms | 1,886 ms | 7,545 ms |

Carrying the app's 16-byte UUIDs costs about 12 bytes more per packet than a short ID; that was
chosen over an ID translation table (RD-004). Proposed starting setting **SF9/125 kHz/CR 4/5**,
with spreading factor as an experiment variable. The firmware keeps a rolling airtime budget
(limit set from the TRCSL answer) and reports `ERROR AIRTIME_LIMIT` rather than dropping silently.

### 3.7 Firmware details (as implemented in `firmware/`)

| Item | Value |
|---|---|
| Caches | Forwarding (src, msg_id, attempt) and delivery (src, msg_id): 64 entries, 10 min |
| Relay delay | Uniform 0.5–2 × the packet's airtime; channel-activity check first, 50–250 ms back-off if busy |
| TEXT timeout before retry | (hop limit + 1) × 3 × (airtime TEXT + airtime ACK) + 2 × airtime ACK + 1 s |
| SOS repeats | First + 3 more 5 s apart + 10 more 60 s apart; attempt field = min(repeat, 3) |
| Who ACKs | TEXT: the destination, once per attempt, only while a phone has the USB port open (native USB boards can tell; bridge boards assume yes). SOS: every node, once |
| ACK packet IDs | A fresh random UUID per ACK packet (header `msg_id`); the payload carries the referenced ID |
| Airtime budget | Token bucket over one hour, `ECOLINK_DUTY_PERMILLE` (default 100 = 10 %, placeholder until the band rule is known). Phone TEXT over budget → `ERROR AIRTIME_LIMIT`; relays/ACKs over budget are dropped and logged; SOS always goes |
| Clock | Taken from the phone's `created_at`; lines from a node that never saw a phone carry `1970-01-01T00:00:00.000Z` |
| Log lines | `EVT <uptime µs> TX|RX|RETRY|GAVE_UP|DROP_AIRTIME|TX_FAIL <type> src= dst= last= id= att= hop=remaining/initial len= [toa=ms] [rssi= snr= hops=]` — not JSON, so the app ignores them; they are the raw data for the experiments |
| Serial commands | `!stats`, `!id`, `!forget-phone`, `!reboot` (for a person at a serial monitor) |

## 4. Not in v1 (stated limitations)

- No encryption or authentication on RF: anyone with a LoRa radio on the same settings can read
  messages or forge an SOS/ACK. Designed extension: AES-CCM with a per-deployment key.
- **SOS cancel/resolve are not sent over RF.** They change the phone's own record and are synced
  to the cloud (as the app does today); other phones keep showing the alert. Designed extension:
  an SOS action byte (RAISE/CANCEL) in the SOS payload.
- No fragmentation, routing tables or time synchronisation between nodes.
