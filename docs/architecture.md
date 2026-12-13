# EcoLink System Architecture

Status (2026-12-13): the mobile app is implemented (radio and cloud links simulated); the cloud is
implemented and tested locally, not yet deployed; firmware is written and host-tested but not yet run on hardware; no hardware has been bought.
*Approved* items come from the signed proposal (28–29 May 2026); everything else is a design
decision recorded in `research-decisions.md`.

## 1. Scope (approved objectives, unchanged)

1. RF mesh network for off-grid device-to-device communication.
2. Flutter mobile app connected to an ESP32-based device over USB-OTG for text messaging.
3. Real-time SOS alerts propagated across multiple nodes.
4. Opportunistic cloud synchronisation with AWS IoT Core and MQTT.
5. Monitoring dashboard with MySQL and Grafana: traveller locations, communication activity, alerts.

Approved method (proposal §4): Design Science Research Methodology; edge, communication and cloud
layers; "AWS IoT Core will provide MQTT communication … Incoming messages will then be processed
using AWS Lambda and stored in a MySQL database. Finally, Grafana will provide visualization."

## 2. Components

```mermaid
flowchart LR
    subgraph T1["Traveller 1"]
        P1["EcoLink app<br/>SQLite + sync queue"] <-- "USB-OTG<br/>JSON lines" --> N1["Node<br/>ESP32-C3 + LoRa"]
    end
    subgraph T2["Traveller 2"]
        P2["EcoLink app"] <-- USB-OTG --> N2["Node"]
    end
    R["Relay node<br/>(no phone)"]
    N1 <-. "LoRa, binary packets" .-> R <-. LoRa .-> N2
    N1 <-. LoRa .-> N2
    subgraph Cloud["AWS (when a phone has Internet)"]
        IOT["AWS IoT Core<br/>MQTT broker + rule"] --> ING["Ingest Lambda"] --> DB[("MySQL")] --> G["Grafana"]
        ING -- "on success" --> ACK["Ack Lambda"] --> IOT
    end
    P1 -- "MQTT over WebSocket<br/>Cognito guest identity" --> IOT
    P2 -.-> IOT
```

| Component | Responsible for | Not responsible for |
|---|---|---|
| EcoLink app | User actions, local database, message/SOS lifecycles, packet validation, cloud sync queue and upload | RF routing |
| Attached node (the app calls it the **gateway**) | USB link to its phone, JSON ⇄ RF translation, transmission, relaying, duplicate detection, hop limit, RF acknowledgements | Message history; Internet |
| Relay node | Relaying, beacons | Anything app-related |
| AWS IoT Core | Authenticated MQTT for phones; rule that hands uploads to Lambda | Storing data; retrying for the phone |
| Ingest Lambda | Validate, store once (keyed on app IDs), produce the ack | Talking to phones directly |
| Ack Lambda | Publish the ack to the phone after the database commit | — |
| MySQL / Grafana | System of record / read-only monitoring | — |

**Terminology.** In this project *gateway* means the node plugged into a phone (as in the app).
The Internet uplink is the **phone itself**; there is no separate Internet gateway node.

## 3. The seven facts that must stay distinct

| # | Fact | Evidence | Where it is recorded |
|---|---|---|---|
| 1 | Saved on the phone | Database write | Message `local` / SOS `triggered` |
| 2 | Handed to / accepted by the attached node | USB write succeeded; node ACK `stage: gateway` | Message `sentToGateway` (set on the write; the ACK adds no separate state) / SOS `sentToGateway` then `acknowledged` |
| 3 | Transmitted on air | Node's experiment log (TX done) | Firmware log only |
| 4 | Forwarded by a relay | Relay's experiment log | Firmware log only |
| 5 | Received by the destination node | RF ACK `DELIVERED` → node ACK `stage: delivered` | Message `delivered` |
| 6 | Accepted by the cloud broker | MQTT PUBACK | Not used as "synced" |
| 7 | Stored in the cloud database | Ack `status: persisted` | Sync item `synced` |

Facts 3 and 4 are measured from firmware logs for the experiments; the app does not display them.
For messages the app does not separate "written to the node" from "accepted by the node"; the
firmware log records acceptance, so the experiments do not depend on it.
Facts 1–5 and 6–7 are independent: a message can be stored in the cloud without being delivered,
and the reverse.

## 4. Data flows

**Message, phone A to phone C through relay B.** The app writes the message (`local`) and its sync
row in one transaction, marks it `queued`, sends it over USB if the node is connected
(`sentToGateway`) and keeps it queued otherwise. Node A replies `ACK gateway`, transmits; relay B
rebroadcasts with the hop limit reduced; node C passes it to phone C over USB and sends an RF
`DELIVERED` ACK back to A; node A passes it to phone A as `ACK delivered` with `source_id` = phone
C's node ID (the app accepts delivery only from the recipient) → `delivered`.

**SOS.** Broadcast with priority. Every node that receives it rebroadcasts once and sends an RF
`SOS_RECEIVED` ACK to the origin; the origin node reports `ACK propagated` with `nodes_reached` to
its phone. Phones that receive the SOS store it as `propagated` (and queue it for the cloud).

**Opportunistic synchronisation.** Each phone uploads its own outgoing messages, its own SOS events
and status changes, and every SOS it has received from others. When any phone gets Internet
access, its queue drains to the cloud; an SOS reaches the cloud if *any* phone that heard it gets
online. The cloud merges copies of one SOS from several phones (`sos_reach` counts them).

## 5. Offline-to-online behaviour

| Scenario | Behaviour |
|---|---|
| A. No Internet anywhere | Messaging and SOS work over RF; sync queues grow on each phone |
| B. A phone gets Internet | Its queue uploads oldest first; each item is marked synced only on `persisted` |
| C. Internet drops mid-upload | Unacknowledged items stay pending and retry with backoff (30 s doubling, 1 h cap) |
| D. Duplicates and delays | One UUID per message/SOS end to end; primary keys in the app database and MySQL; every copy logged in `sync_receipts`; original `created_at` kept beside cloud receive times |

Clocks: phone times (`created_at`, `queued_at`, `sent_at`) are network-set and approximate; cloud
times come from Lambda. Firmware uses its own uptime for intervals.

## 6. App internal architecture (implemented)

Feature-based clean architecture, Riverpod, GoRouter, Drift/SQLite (see the app's
`docs/architecture.md`). The two seams to the outside world:

| Interface | Today | Real implementation |
|---|---|---|
| `DeviceTransport` | `SimulatedDeviceTransport` | USB serial transport — when hardware exists |
| `CloudGateway` | `SimulatedCloudGateway` | AWS uploader — `app-cloud-uploader-prompt.md` |

## 7. Known risks

| Risk | Consequence | Response |
|---|---|---|
| Legal LoRa band/power/duty cycle unconfirmed | No hardware can be bought | TRCSL — `hardware-integration.md` §3 |
| Schedule (testing was planned to end 21 Sep 2026) | Less time for experiments | Hardware first; cloud and app work in parallel |
| No authentication on RF; guest identities in the cloud | Forged packets or uploads possible | Stated limitations with designed extensions |
| Flooding does not scale | Airtime collapse beyond a few nodes | Measure and report |
| Phone powers its node over USB | Battery drain, brown-outs | Measure energy |
| Single cloud host | Sync pauses while it is down | Phones keep queues; nothing lost |
