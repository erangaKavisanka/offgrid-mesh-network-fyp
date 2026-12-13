# Experimental Methodology — initial plan

Status (13 Dec 2026): **plan only. No experiment has been run and no result exists.** Sample sizes, targets and
procedures are proposals to agree with the supervisor *before* data collection; changes after data
collection starts are logged in `research-decisions.md` with the reason.

## 1. Research questions

| RQ | Question | Objectives |
|---|---|---|
| RQ1 | How do packet delivery ratio and latency of the multi-hop network vary with hop count, distance and spreading factor? | 1, 2 |
| RQ2 | How quickly and how reliably does an SOS reach other nodes, and how does that compare with ordinary messages under the same conditions? | 3 |
| RQ3 | When a phone regains Internet access, how long until its locally queued messages and SOS events (including SOS heard from others) are durably stored in the cloud, and are any lost or duplicated across connectivity changes and restarts? | 4, 5 |
| RQ4 | What is the energy cost per message for each node role? | 1 |

## 2. Metrics — operational definitions

| Metric | Definition | Source of truth |
|---|---|---|
| Packet Delivery Ratio (PDR) | Unique messages delivered to the destination firmware ÷ messages submitted by the origin | Origin and destination firmware logs, joined on `message_id` |
| Acknowledged delivery ratio | Messages for which the origin received `DEST_ACK` ÷ messages submitted. Always ≤ PDR; the gap is ACK loss. | Origin log |
| Message loss | 1 − PDR; cross-checked by sequence-number gaps at the destination | Destination log |
| End-to-end latency (one-way) | Destination RX-done time − origin TX-start time, first copy only | Bench only (§4) |
| Round-trip time | `DEST_ACK` time − first TX-start time, both on the origin's clock | Origin log; valid in the field |
| SOS propagation time | Per receiving node: RX-done − SOS first TX-start. Also time to first acknowledgement at the origin. | As latency / RTT |
| Hop count | `initial − remaining + 1` from the received header | Destination log |
| Duplicate delivery rate | Copies passed to the application layer beyond the first ÷ unique messages delivered. Radio-level duplicate copies are reported separately. | Destination firmware and app DB |
| Communication range | Greatest distance at which PDR ≥ 90 % for a stated configuration and environment | Distance series |
| Synchronisation delay | (a) cloud `received_at` − time the phone's connectivity returned (recorded by the test script); (b) `received_at` − `queued_at` (`sync_metrics.sync_delay_s`, creates only: the app keeps `queued_at` when it re-queues an update, so update delays would be overstated); (c) ack latency on the phone | `sync_receipts`, phone log |
| Sync completeness / duplication | Rows in MySQL ÷ unique items in the phone's sync queue; rows per ID (must be 1); duplicate receipts ÷ uploads | App database export vs SQL |
| SOS reach | Number of distinct phones that uploaded each SOS (`sos_reach`) | SQL |
| Energy per message | ∫ power dt over a run ÷ messages originated (and separately per relayed message), minus idle baseline | Power instrument |
| Airtime | Sum of time-on-air per node per run; compared with calculated values in `protocol.md` §3.6 | Firmware log |

## 3. Variables

- **Independent:** hop count (1, 2; 3 if a fourth node exists); inter-node distance; environment
  (indoor bench, open line-of-sight, vegetated/obstructed); spreading factor (7, 9, 12); payload
  size (20 and 120 bytes); offered load (interval between messages); message class (TEXT vs SOS);
  offline duration and queue length before connectivity returns.
- **Controlled and recorded for every run:** frequency, bandwidth (125 kHz), coding rate, transmit
  power, antenna type and height, node positions (GPS), firmware and protocol version (git commit),
  date/time, weather, battery state, phone model.
- **Forcing multi-hop:** on a bench all nodes hear each other, so a relay is never *required*. Use
  real separation where possible; otherwise a firmware receive filter that ignores packets from a
  configured node ("A cannot hear C"). The filter method must be stated in the thesis because it
  removes real-world collisions between hidden nodes from the picture.

## 4. Timing method

Nodes have no shared clock, so one-way latency cannot be measured by subtracting timestamps from
different devices.

- **Bench (one-way latency):** all nodes connected by USB to one logging laptop. Each firmware
  emits a log line at TX-start and RX-done containing `message_id` and its own microsecond uptime;
  the logger also stamps arrival with the laptop clock. Laptop stamps give cross-node intervals;
  the USB/OS jitter is estimated by a calibration run (a GPIO edge wired between two nodes, logged
  by both) and reported as measurement uncertainty.
- **Field (nodes far apart):** report round-trip time and time-to-first-ACK, which need only the
  origin's clock. One-way latency in the field is reported only if a GPS pulse-per-second reference
  is added to the nodes — optional extension.
- **Cloud:** phone clocks are network-set and approximate; cloud times come from the ingest
  function and database. `created_at` from a phone clock is treated as approximate.
- Phone-side UI timestamps are not used for latency; they include app scheduling delays. Tap-to-
  `DEVICE_ACCEPTED` time is reported separately as the app/serial overhead.

## 5. Experiments

| ID | Scenario (context doc §12) | Setup | Varies | Primary outputs |
|---|---|---|---|---|
| E1 | Two-node direct | A → C in range | SF, payload, distance | PDR, latency/RTT, range |
| E2 | Three-node relay | A → B → C, A and C out of mutual range (or filtered) | SF, payload | PDR, latency, hop count, radio duplicates |
| E3 | RF with no internet | E2 with every phone offline (aeroplane mode + USB) | — | PDR unchanged vs E2; sync-queue growth |
| E4 | SOS propagation | SOS from A with B, C listening | hops, SF | Propagation time per node, time to first ACK, miss rate |
| E5 | Internet becomes available | Phone builds up N queued items offline, then Wi-Fi/mobile data is switched on | N = 10, 50, 200; offline 5 min – 1 h | Sync delay (a)–(c), completeness |
| E5b | Opportunistic SOS | SOS raised by phone A (stays offline); heard by phones B and C; only C goes online | — | Time until the SOS is in the cloud; `sos_reach` |
| E6 | Internet disappears | Cut the phone's connection mid-upload, restore | cut point | Completeness, rows per event, re-publish count |
| E7 | Repeats and duplicates | Force retransmissions (drop ACKs by filter); resubmit same ID from app | — | Duplicate delivery rate (target 0), radio duplicates |
| E8 | Distance and conditions | E1/E2 across environments | distance steps, environment | PDR vs distance, RSSI/SNR, range |
| E9 | Increasing hop count | Chain of 3 hops | hops | Latency and PDR vs hops — **only if a fourth node is available** |
| E10 | Restart recovery | Kill and restart the app mid-upload and mid-outbox; power-cycle the attached node | — | Items lost (target 0), duplicates (target 0), recovery time |
| E11 | Energy | Each role (origin node, relay, idle listener) at a fixed message rate; phone battery drain while powering its node | SF, role | mJ per message, idle power, estimated runtime |
| E12 | Baseline comparison | Same boards and sites running Meshtastic, if it supports the chosen board/radio — **feasibility to verify** | — | PDR, latency under matched radio settings |

## 6. Sample sizes and analysis

- **PDR:** 200 messages per configuration, in at least 3 separate runs. With n = 200 the 95 %
  Wilson interval is about ±4 percentage points at 90 % PDR and at most ±7 at 50 %. Report the
  proportion with its Wilson interval, per run and pooled.
- **Latency / RTT:** at least 100 delivered messages per configuration. Report median,
  interquartile range, 95th percentile and maximum, with a distribution plot. Means alone are not
  reported, as retransmissions make the distribution multi-modal.
- **SOS:** at least 30 activations per hop-count × SF cell.
- **Sync:** at least 10 connectivity cycles per queue length; rehearse first with `cloud/lambda/ecolink_cloud/phone_sim.py` (synthetic, never reported).
- **Energy:** at least 3 runs of 10 minutes per role and configuration.
- Message interval is chosen so the offered airtime stays inside the legal/duty limit; the value is
  recorded. A separate load series may deliberately approach saturation.
- Comparisons between two configurations: two-proportion test for PDR; Mann–Whitney U for latency.
  State effect sizes, not only p-values.
- Runs are never discarded for giving poor results. A run is excluded only for a documented
  procedural fault (e.g. antenna found disconnected), and the exclusion is listed.

## 7. Provisional success criteria — to confirm with the supervisor

These are targets for judging the prototype, not predictions:

| Criterion | Provisional target |
|---|---|
| Bench PDR, 1 hop and 2 hops, SF9 | ≥ 95 % |
| Duplicate delivery to the application | 0 |
| SOS received by every in-range node (2 hops, bench) | ≥ 99 % of activations, with propagation time reported against the calculated airtime floor |
| Events lost across E6 and E10 | 0 |
| Rows per event in MySQL | exactly 1 |

"Minimal delay" in Objective 3 needs a number. Proposed framing: report SOS propagation time as a
multiple of the unavoidable airtime for that hop count and SF (e.g. 2 hops at SF9 has a floor near
0.45 s from the SOS airtime alone), rather than against an arbitrary absolute threshold.

## 8. Data management

- Raw logs are kept unmodified under `experiments/<date>_<id>/raw/` with a `run.json` describing
  every controlled variable; analysis scripts read raw logs and are committed, so every figure in
  the thesis can be regenerated.
- Log format: one JSON object per line from firmware (`t_us`, `node`, `event`, `message_id`,
  `rssi`, `snr`, `hop`, …) — to be specified in `testing.md` when firmware work starts.
- Demo-mode/simulated data is never stored alongside or mixed with experimental data.

## 9. Threats to validity (to expand in the thesis)

Three nodes cannot show scaling behaviour; single site and season; software receive filter is not
real hidden-node topology; phone and laptop clock jitter; one hardware sample per role;
co-channel interference uncontrolled; no security overhead in v1, so airtime figures are optimistic
relative to a secured protocol.
