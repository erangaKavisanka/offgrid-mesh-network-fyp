# HybridRFComm — EcoLink

<p align="center">
  <img src="docs/architecture/highlevel.png" width="100%">
</p>

Final-year research project, Faculty of Computing, University of Sri Jayewardenepura:
**"A Hybrid RF-Based Off-Grid Communication Network with Opportunistic Cloud Synchronization for
Real-Time Traveller Safety and Emergency Response."**

Travellers each carry a phone running the **EcoLink** app, plugged by USB-OTG into an ESP32-C3 +
LoRa node. Nodes relay text messages and SOS alerts without mobile coverage. Whenever any phone
gets Internet access, it uploads what it holds — its own messages and SOS events, and SOS alerts
heard from others — to AWS IoT Core; AWS Lambda stores them in MySQL and Grafana shows them.

## Status (13 December 2026)

| Part | Where | Status |
|---|---|---|
| Mobile app (EcoLink) | [Mobile-app](https://github.com/erangaKavisanka/Mobile-app) | Implemented, 132 tests; radio link and cloud upload simulated |
| App's AWS uploader | Mobile-app | Specified: `docs/app-cloud-uploader-prompt.md` |
| Protocol | `docs/protocol.md`, `tools/protocol_ref/` | Specified to match the app; 16 reference tests |
| Cloud (IoT Core, Lambda, MySQL, Grafana) | `cloud/` | Built; 33 + 10 tests; one-command rebuild and check (`cloud/tasks.py`); CI on push; **not yet deployed** |
| Node firmware | `firmware/` | Written and host-tested (21 tests, simulated radio); not yet run on an ESP32 |
| Hardware | `hardware/` | Not bought — frequency band pending TRCSL |
| Experiments | `docs/experimental-methodology.md` | Planned; no results |

## Technology

| Layer | Technology |
|---|---|
| Mobile | Flutter, Dart, Riverpod, Drift (SQLite) |
| Embedded | ESP32-C3, LoRa SX1278 (RA-02) — band to be confirmed |
| Cloud | AWS IoT Core (MQTT), Amazon Cognito, AWS Lambda (Python), MySQL 8, Grafana, AWS CDK |

## Repository structure

```text
docs/        architecture, protocol, state machines, hardware checks, methodology, testing, decisions
cloud/       lambda/ (ingest + ack functions, simulator), mysql/, grafana/, infra/ (AWS CDK)
firmware/    node firmware (ESP32-C3 + LoRa, PlatformIO); hardware steps: docs/hardware-day-guide.md
hardware/    schematics, PCB, enclosure (not started)
tools/       protocol_ref/ — executable protocol reference and golden vectors
```

The mobile app lives in its own repository (linked above).

## Documents

| Document | Contents |
|---|---|
| `docs/architecture.md` | Components, the seven delivery facts, data flows, offline/online behaviour, risks |
| `docs/protocol.md` | USB (as implemented in the app), RF packet format, forwarding, ACKs, airtime |
| `docs/state-machines.md` | Message, SOS, sync-item and connection lifecycles as implemented |
| `docs/hardware-integration.md` | What to verify before buying hardware |
| `docs/experimental-methodology.md` | Research questions, metrics, experiments E1–E12 |
| `docs/research-decisions.md` | Decision log and open questions for the supervisor |
| `docs/testing.md` | What is tested and what has actually been run |
| `docs/app-cloud-uploader-prompt.md` | Claude Code prompt for the app's AWS uploader |
| `cloud/README.md`, `cloud/infra/README.md` | Cloud contract, running locally, deploying to AWS |

## Roadmap

- [x] Research proposal and literature review (JCoS 2026)
- [x] Flutter mobile app with offline storage
- [x] System design and protocol
- [x] Cloud synchronisation and dashboard (code)
- [ ] Cloud deployed to AWS and checked with the simulator
- [ ] App AWS uploader
- [ ] Hardware (after TRCSL confirms the band)
- [ ] Node firmware: LoRa communication, mesh, SOS
- [ ] Integration: app ⇄ node ⇄ mesh ⇄ cloud
- [ ] Performance evaluation (E1–E12) and thesis

## License

MIT License
