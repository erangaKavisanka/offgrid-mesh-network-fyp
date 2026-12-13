# Testing

What tests exist, how to run them, and what has actually been run. A suite is listed as passing
only with the date and environment it ran in.

## 1. Results so far

| Suite | Where | Command | Last run | Result |
|---|---|---|---|---|
| Mobile app | `Mobile-app/test/` | `flutter test` | Recorded in the app's `docs/testing.md` (Flutter 3.47.7) | 132 passed |
| Protocol reference | `tools/protocol_ref/` | `python3 -m unittest` | 2026-12-13, Python 3.13 | 16 passed (golden serial line's date corrected to 2025-12-13 to match the packet's timestamp) |
| Firmware node core | `firmware/test/host/` | `run_tests.sh` | 2026-12-13, g++ 13.3 with AddressSanitizer + UBSan, ArduinoJson 7.4.2 | 21 tests, 638 checks passed: golden packet from the golden serial line; codec; airtime table; USB protocol as the app speaks it; 2–4-node simulated networks (relay, full mesh, hop limit, lost TEXT/ACK retried, SOS reach and repeats, beacons, 30 % random loss with no false delivery ACK) |
| Firmware radio layer | `firmware/test/radio_api/` | `check.sh` | 2026-12-13, RadioLib 8.0.0 | Type-checks for SX1278 and SX1262 (not a hardware test) |
| Firmware ESP32 build | `.github/workflows/firmware.yml` | runs on push | **Not yet run** (no ESP32 toolchain reachable here) | — |
| Cloud: contract, ingest, signing, end to end, task runner | `cloud/lambda/tests/` | see `cloud/README.md` | 2026-12-13, Python 3.13, MariaDB 10.11, Mosquitto | 49 passed, including all nine upload kinds the app really sends (`tests/fixtures/app_payload_examples.json`) |
| `tasks.py local check` | `cloud/` | `python tasks.py local check` | 2026-12-13, same stand-ins | Passed with 3 simulated phones sending messages, message updates, SOS create/resolve, locations and node status (one row per ID in all four tables); earlier failed correctly with ingestion stopped and with the broker unreachable |
| CI (GitHub Actions) | `.github/workflows/cloud.yml` | runs on push | **Not yet run** — runs when pushed | Adds MySQL 8.4 |
| Cloud infrastructure templates | `cloud/infra/tests/` | `pytest tests` | 2026-12-13, aws-cdk-lib 2.x, offline | 10 passed; `cdk synth` and `cfn-lint` (no errors) |

The cloud suite covers: every validation rule of the upload contract; message stored once on
re-send; SOS copies from several phones merged, status only moving forward, closing final, and an
update arriving before its create; views (`active_sos` hides simulated SOS, `sos_reach`,
`latest_positions`, `sync_metrics`); rejected uploads recorded and acked; 200 queued items with 25 %
deliberate re-sends through a real broker; redelivery after a simulated database failure; the ack
Lambda; and the hand-written SigV4 WebSocket signature against botocore's.

## 2. Not tested yet

- MySQL 8.4 itself until CI first runs (MariaDB 10.11 was used here). Writing the CI job found
  that MySQL 8.4's default sign-in needs the `cryptography` package; it is now a dependency.
- Docker Compose and `tasks.py local up` (no Docker daemon here), Grafana rendering the dashboard.
- Anything on AWS: Cognito login, IoT Core, the rule, both Lambdas, the host.
- The app's AWS uploader (not written yet) and the app on a real phone beyond a single launch.
- Firmware on a real ESP32, the radio, and the USB link to a phone — no hardware yet. The app's USB transport is specified in `docs/app-usb-transport-prompt.md` (not written yet).

## 3. Planned levels

| Level | Scope | Needs |
|---|---|---|
| App unit/widget | As in the app repo, plus tests for the AWS uploader with fakes | Flutter |
| Protocol conformance | App and firmware reproduce `tools/protocol_ref/vectors.txt` | — |
| Cloud on AWS | `phone_sim aws` → 20/20 persisted, rows in MySQL, dashboard shows them | AWS account |
| Hardware-in-the-loop | Phone ⇄ node serial session; two-node RF exchange | Hardware |
| Experiments | E1–E12 (`experimental-methodology.md`) | Hardware + AWS |

## 4. Rules

- Web runs of the app validate UI only; USB is validated only on Android with a real board.
- Mock and simulator results show that code follows the protocol; they say nothing about radios.
  Keep the two apart in every report.
- A protocol change updates the reference model, its vectors and both implementations together.
- Thesis results cite experiment run IDs, never test suites.
