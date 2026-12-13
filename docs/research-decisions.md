# Research Decisions Log

Each entry: decision, alternatives, reasoning, evidence, consequences, validation still required.
Status: **Accepted** (built and in use), **Proposed** (awaiting supervisor review), **Open**,
**Superseded**. No entry changes the approved objectives. Last consolidated 2026-12-13, when the
design documents were aligned with the implemented app and the approved proposal.

---

## RD-001 — The phone is the USB host; the node is a USB serial device
- **Status:** Accepted
- **Decision:** "USB-OTG" in Objective 2 means the Android phone in USB host mode; the ESP32-C3 node is a USB device with a serial port.
- **Reasoning:** The ESP32-C3's USB block is a fixed-function Serial/JTAG *device*; it cannot be a host and does not need to be.
- **Evidence:** Espressif ESP-IDF, *USB Serial/JTAG Controller Console* (ESP32-C3).
- **Consequences:** Android USB-host serial plugin needed in the app; a phone-attached node cannot sleep; the phone powers the node.
- **Validation required:** Bench test with the real phone and board (`hardware-integration.md` §1).

## RD-002 — USB framing: one JSON object per line (as implemented in the app)
- **Status:** Accepted (supersedes the earlier `$EL,<json>*<crc16>` proposal)
- **Decision:** Plain UTF-8 JSON, one message per line, ≤ 512 bytes. Lines not starting with `{` are device logs.
- **Alternatives:** Prefix + CRC-16 per line (detects corruption on bridge-chip boards; not what the app implements); binary framing (COBS + CBOR).
- **Reasoning:** The app already implements and tests this; native USB on the ESP32-C3 is CRC-protected end to end, and the app validates every field and drops malformed lines.
- **Consequences:** On boards with a USB-UART bridge, rare corruption on the UART leg would surface as a dropped line (logged). Revisit only if seen in bench tests.
- **Validation required:** Bench test; count dropped lines.

## RD-003 — Compact binary RF packets with a 32-byte header
- **Status:** Accepted (implemented in `firmware/`, host-tested; not yet on hardware)
- **Decision:** RF packets are binary (`protocol.md` §3); the node translates JSON ⇄ binary. Text ≤ 160 UTF-8 bytes, SOS note ≤ 60; one message is one packet.
- **Alternatives:** JSON over RF ("Hello" is 253 bytes as the app's JSON vs 42 bytes binary: about 4.3× the airtime at SF9); Protobuf; fragmentation.
- **Reasoning:** Airtime, collisions and duty-cycle headroom all grow with bytes.
- **Evidence:** Calculated airtime table, `protocol.md` §3.6 (calculation, not measurement).
- **Consequences:** The app must enforce the 160-byte text limit (change specified in `app-cloud-uploader-prompt.md`).
- **Validation required:** Measured vs calculated airtime.

## RD-004 — The app's IDs are used unchanged end to end
- **Status:** Accepted (supersedes the earlier `<src>-<8 hex>` IDs and 4-hex node IDs)
- **Decision:** Message/SOS ID = the app's UUID v4, carried as 16 raw bytes on RF and stored as-is in MySQL. Node ID = the app's `ECO-XXXXXX`, carried as 24 bits on RF.
- **Alternatives:** Short RF IDs with a translation table in each node (saves ~12 bytes per packet but adds state that is lost on reboot); changing the app's ID scheme (rework of tested code and data).
- **Reasoning:** One ID everywhere makes duplicate detection, retries and analysis simple and robust.
- **Consequences:** +12 bytes per packet (about 41 ms more airtime at SF9). Node IDs are random 24-bit values: collision chance in a 10-node deployment is about 3 in a million.
- **Validation required:** E7 and E10.

## RD-005 — Baseline routing is managed flooding
- **Status:** Accepted (design)
- **Decision:** Hop-limited flooding with forwarding and delivery caches, random rebroadcast delay, channel-activity detection and overhearing suppression; end-to-end RF ACK with up to 3 origin attempts for text.
- **Alternatives:** AODV-style route discovery; distance-vector (LoRaMesher); Meshtastic's SNR-weighted flooding; adopting Meshtastic firmware.
- **Reasoning:** With three or four nodes a routing table adds overhead without measurable benefit; flooding is simple to implement correctly and to instrument. Own firmware is needed to control the app protocol and instrument the experiments.
- **Evidence:** Literature positioning to be added from the published JCoS 2026 review (Ariyarathna, *A Review and Comparative Analysis of RF-based Offline Communication Systems and IoT Integration Approaches for Traveller and Hiker Safety*), plus Meshtastic, LOCATE (Sciullo et al., Ad Hoc Networks 96, 2020) and Höchst et al. (ISCRAM 2020).
- **Consequences:** Does not scale; report radio-level duplicate counts.
- **Validation required:** E2, E7, E9; E12 if feasible.

## RD-006 — Cloud path: AWS IoT Core rule → AWS Lambda → MySQL, ack after commit
- **Status:** Accepted (implemented in `cloud/`; matches the approved method)
- **Decision:** An IoT rule passes each phone upload to an ingest Lambda, which writes to MySQL keyed on the app's IDs. The Lambda's *success destination* is a second (ack) Lambda that publishes `persisted` to the phone, so the phone hears it only after the commit.
- **Alternatives:** Treat MQTT PUBACK as "synced" (only means the broker received it); a subscriber service instead of Lambda (RD-010, superseded); ingest Lambda publishing the ack itself (it runs inside the VPC, so that needs a NAT gateway or VPC endpoint with a monthly cost).
- **Reasoning:** The proposal specifies Lambda; IoT Core has no rule action that writes to MySQL; IoT invokes Lambda asynchronously, which is what makes a success destination possible.
- **Evidence:** AWS IoT developer guide (Lambda rule action, rule actions list); AWS Lambda destinations documentation. 33 automated tests (local runner reproduces the same path); `cloud/tasks.py` rebuilds and checks it in one command; CI runs the tests against MySQL 8.4 on every push.
- **Consequences:** Two small functions; the ingest function's database password is visible in its configuration (stated limitation).
- **Validation required:** First deploy; E5, E5b, E6.

## RD-007 — Phones are the Internet uplink, using Cognito guest identities
- **Status:** Accepted (cloud side implemented; app side specified)
- **Decision:** Each phone uploads its own sync queue (own messages, own SOS events and changes, and SOS events heard from others) when it has Internet access, over MQTT over WebSocket to IoT Core. It authenticates as an unauthenticated (guest) Cognito identity using the **basic** flow; an IAM role limits it to its own client ID and its own two topics.
- **Alternatives:** A dedicated gateway node with Wi-Fi and a device certificate (earlier design; not what the app or the proposal diagram shows); per-phone X.509 certificates (provisioning burden); Cognito user-pool sign-in (stronger identity; more app work); Cognito *enhanced* flow (its built-in session policy for guests contains no AWS IoT actions, so phones would be refused).
- **Reasoning:** Matches the implemented app (`SyncService`, `CloudGateway`) and the proposal's architecture diagram (SQLite → Internet → MQTT). No AWS credentials are stored in the app.
- **Evidence:** AWS IoT developer guide, *Authorization with Amazon Cognito identities*; AWS managed policy `AmazonCognitoUnAuthedIdentitiesSessionPolicy` (checked 2026-12-13: no `iot:` actions). The simulator's SigV4 signing matches botocore exactly (test).
- **Consequences:** Anyone who extracts the identity pool ID from the app can upload (validated, own topics only) — a stated limitation. "Opportunistic" now means *any* phone that heard an SOS can carry it to the cloud.
- **Validation required:** Simulator against real AWS; then the app on a real phone.

## RD-008 — Frequency band and radio module — **OPEN, blocks procurement**
- **Status:** Open
- **Evidence so far:** LoRa Alliance RP002-1.0.3 lists 433.05–434.79, 868–869 and 920–924 MHz for Sri Lanka; this is not the regulation and gives no power or duty-cycle limits. The project names the SX1278 (433 MHz).
- **Validation required:** TRCSL confirmation (`hardware-integration.md` §3).

## RD-009 — Executable protocol reference with golden vectors
- **Status:** Accepted
- **Decision:** `tools/protocol_ref/` (Python, no dependencies) models the USB and RF formats; app and firmware tests must reproduce `vectors.txt`.
- **Evidence:** 16 tests pass (2026-12-13).

## RD-010 — Subscriber service instead of Lambda
- **Status:** Superseded by RD-006 (2026-12-13) — reverted to the approved Lambda method once the Lambda→ack networking cost was avoided with a success destination.

## RD-011 — Cloud infrastructure as code with AWS CDK (Python), one stack
- **Status:** Accepted (implemented in `cloud/infra/`; never deployed)
- **Decision:** One CDK stack creates the Cognito identity pool and phone role, IoT rule, both Lambdas, a one-AZ VPC with no NAT gateway, an ARM EC2 host running MySQL + Grafana in Docker with no inbound access except MySQL from the ingest Lambda, a retained encrypted data volume, the database secret and an optional budget alert.
- **Alternatives:** Manual console setup (not reproducible); Terraform; Amazon RDS for MySQL (managed, but a second paid instance plus Grafana still needs a host).
- **Reasoning:** Reproducible experiment environment, easy teardown, one language across the cloud code.
- **Evidence:** 10 template tests; `cdk synth` with real ARM64 Lambda bundling; `cfn-lint` (no errors).
- **Validation required:** First deploy and teardown.

## RD-012 — Terminology: "gateway" is the node attached to a phone
- **Status:** Accepted
- **Decision:** Follow the app: the ESP32 plugged into a phone is its *gateway*; there is no separate Internet gateway node.
- **Consequences:** Thesis text and figures must use this meaning consistently.

---

# Open decisions for the supervisor

| ID | Question | Why it matters | Proposed default |
|---|---|---|---|
| OD-1 | Band and module (RD-008) | Blocks all hardware purchases | — |
| OD-2 | Traveller locations for Objective 5: is "location attached to SOS and to messages when the user chooses" enough, or is a periodic position beacon needed? | Airtime, privacy, dashboard | Current app behaviour; add a beacon only if required |
| OD-3 | Security: none in the prototype, reported as a limitation? | Forged SOS is a real hazard; examiner question | Yes, with a designed extension |
| OD-4 | Firmware framework — **decided:** Arduino-ESP32 + RadioLib 8.0.0 + ArduinoJson 7.4.2 under PlatformIO (`firmware/`) | All embedded work | Done |
| OD-5 | Should message text be stored in the cloud at all? | Privacy and ethics | Store, never display |
| OD-6 | Should SOS cancel be sent over RF in v1? | Other phones keep showing a cancelled alert | Not in v1; designed extension |
| OD-7 | What number defines "real-time"/"minimal delay" for SOS? | Success criterion for Objective 3 | Report relative to the airtime floor |
| OD-8 | Is a Meshtastic baseline (E12) expected? | Hardware and time | Only if the chosen board/radio is supported |
| OD-9 | Proposal references 4 (Silva & Perera 2024) and 5 (Kularatne & Fernando, IEEE Access 2025) could not be found | Thesis integrity | Verify or replace before the thesis |
