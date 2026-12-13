# firmware/ — EcoLink node (ESP32-C3 + LoRa)

**Status (13 Dec 2026): written and host-tested; not yet built for or run on an ESP32.** The
logic is tested on a laptop with a simulated radio; the radio code is type-checked against
RadioLib 8.0.0. The first real ESP32 build happens on GitHub Actions
(`.github/workflows/firmware.yml`) or with `pio run` on your laptop. Hardware-day steps:
`docs/hardware-day-guide.md`.

## What it does

- **USB (to the phone):** the app's JSON-line protocol, `docs/protocol.md` §2. Answers the
  phone's `HELLO` with `HELLO` (role `gateway`) + `STATUS`; accepts `TEXT`/`SOS`, replies
  `ACK gateway` or `ERROR` (`TOO_LONG`, `INVALID_FIELD`, `QUEUE_FULL`, `AIRTIME_LIMIT`); passes
  `ACK delivered` (with the recipient as `source_id`) and `ACK propagated` (`nodes_reached`).
- **LoRa (to other nodes):** the binary packet of `docs/protocol.md` §3, matching the golden
  vector in `tools/protocol_ref/vectors.txt`; managed flooding with hop limit, forwarding and
  delivery caches, cancelled relays when another node relays first, TEXT retries (3 attempts),
  SOS repeats, delivery/SOS ACKs, neighbour beacons, an hourly airtime budget.
- **Logs:** one `EVT ...` line per transmission/reception with µs uptime, RSSI, SNR, hops and
  airtime — the raw data for the experiments (format in `docs/protocol.md` §3.7).

A node **with** a phone is a gateway for that phone. A node **without** one is a relay: power it
from a power bank, or from a laptop running `tools/node_console.py --listen --log relay.log` to
record its log.

## Layout

| Path | What |
|---|---|
| `lib/ecolink_core/src/rf_codec.*` | RF packet encode/decode, IDs, UUIDs, airtime formula |
| `lib/ecolink_core/src/node.*` | All node behaviour, independent of Arduino (talks to a `Platform` interface) |
| `src/radio_lora.*` | RadioLib 8 wrapper: SX1278 (RA-02, 433 MHz) or SX1262 |
| `src/main.cpp` | Arduino glue: USB serial, radio, flash storage of the phone ID, `!` commands |
| `include/board_config.h` | **Pins and radio settings — edit to match your wiring** |
| `platformio.ini` | Board environments (native USB or USB-UART bridge; SX1278 or SX1262) |
| `test/host/` | Host tests: codec, USB protocol, 2–4-node simulated networks, 30 % loss |
| `test/radio_api/` | Type-checks the radio layer against RadioLib 8.0.0 |

## Build, flash, test

```bash
pip install platformio
cd firmware
pio run -e c3_native_usb_sx1278 -t upload     # or c3_uart_bridge_sx1278 / c3_native_usb_sx1262
pio device monitor                            # see the boot lines; type !id and !stats

test/host/run_tests.sh                        # 21 tests (needs g++; fetches ArduinoJson)
test/radio_api/check.sh                       # radio layer vs RadioLib 8.0.0
```

Radio settings are compile-time (`include/board_config.h` or `-D` flags in `platformio.ini`):
frequency, spreading factor, bandwidth, TX power, duty cycle. **All nodes must use the same
frequency, SF, bandwidth and sync word.** To run an SF experiment, build each SF as its own env,
e.g. add `-D ECOLINK_SF=10`.

## Not verified yet (needs the hardware)

- That `main.cpp` builds for ESP32 (first CI run / first `pio run`), and the pin map for your board.
- Radio range, RSSI, airtime and current draw; whether opening the USB port resets the board.
- The default duty cycle (10 %) and TX power (10 dBm) are placeholders until the band's rules
  are confirmed (`docs/research-decisions.md` OD-1).
- No encryption: anyone on the same LoRa settings can read or forge packets (stated limitation).
