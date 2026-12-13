# Hardware Integration and Pre-Procurement Checks

Status: **no hardware purchased or tested** (13 Dec 2026). The app's README names the LoRa SX1278 (RA-02), a 433 MHz part. Nothing here has been validated on a physical board.
Each statement is tagged:

- **[Confirmed-doc]** — read in vendor/standards documentation on 2026-10-11 (links at the end).
- **[Recalled]** — from general knowledge of the part; must be checked against the datasheet of the
  exact unit before buying.
- **[To verify]** — unknown; needs a document, a seller answer or a bench test.

## 1. USB between phone and node

| Point | Finding | Tag |
|---|---|---|
| ESP32-C3 USB role | The chip contains a fixed-function **USB Serial/JTAG controller**: a USB *device* presenting a CDC-ACM serial port and JTAG. It is not a general USB stack and has no host mode. | Confirmed-doc |
| What "USB-OTG" in Objective 2 therefore means | The **phone** is the USB host (Android USB host mode through an OTG adapter or USB-C); the node is a USB device. The ESP32-C3 does not need OTG. Objective 2 is achievable as written. | Design conclusion |
| Pins | GPIO18 = D−, GPIO19 = D+. These must not be reused for the radio. | Confirmed-doc |
| Sleep | In light sleep the USB controller stops responding and the host may need a physical replug; in deep sleep the device disappears from the host. **Consequence: a phone-attached node cannot use light/deep sleep to save energy without dropping the link.** | Confirmed-doc |
| Console blocking | When no host is reading, console output fills a small buffer and incurs a one-time 50 ms wait. Firmware must not write protocol frames in time-critical radio paths. | Confirmed-doc |
| Board variants | Some ESP32-C3 boards expose the native USB port (CDC-ACM); others route the connector through a USB-UART bridge (CP210x, CH340/CH343). Either can work, but the Android driver differs. | Recalled |
| Flutter plugin | `usb_serial` 0.5.2 is Android-only, last published July 2024; its page lists FTDI, CP210x, PL2303, CH340 and "CDC based" devices. Two years without a release is a maintenance risk. | Confirmed-doc |
| Phone support | Not all Android phones enable USB host mode or supply enough current. | To verify |

**Checks before buying**

1. Identify the exact board (name, revision, schematic). Record whether its USB connector goes to
   GPIO18/19 or to a bridge chip, and which bridge.
2. On the actual test phone(s), confirm USB host works (any USB-OTG device enumerates).
3. Bench test with one board before buying three: phone enumerates the board, permission dialog
   appears, bytes flow both ways at sustained rate, and the port survives a board reset. Note
   whether opening the port resets the board (DTR/RTS behaviour).
4. Measure the board's current draw from the phone during LoRa transmission (see §4).

**Fallback if USB serial proves unworkable on the chosen phone/board:** Bluetooth LE serial (the
ESP32-C3 has BLE). That would change the wording of Objective 2 and therefore needs supervisor
approval; it is recorded here only as the contingency, not adopted.

## 2. MCU and LoRa module compatibility

| Point | Finding | Tag |
|---|---|---|
| RA-02 | Ai-Thinker module based on Semtech SX1278, 410–525 MHz (i.e. a 433 MHz-band part), SPI, 3.3 V logic and supply, up to about +18 dBm, IPEX antenna connector, 2.0 mm pad pitch (needs a breakout to use on a breadboard). | Recalled |
| Signals needed | SPI (SCK, MOSI, MISO, NSS) + DIO0 (interrupt) + RESET = 6 GPIO; DIO1 is useful for CAD/timeout. | Recalled |
| ESP32-C3 pin budget | Small C3 boards expose roughly 11–13 GPIO. After USB (18, 19) and strapping pins (2, 8, 9 — usable with care), six for the radio fits but leaves little spare. Draw the pin map before buying. | Recalled |
| No Internet role on the node | Phones upload to the cloud themselves (RD-007), so nodes need no Wi-Fi, TLS or flash queue. This keeps firmware small; Wi-Fi stays off. | Design |
| Duplicate caches | Two small RAM tables (about 64 entries each) for forwarding and delivery; no flash needed. | Design |
| Newer radio alternative | SX1262-based modules draw less receive current and have better CAD than SX127x. Worth pricing as an alternative. | Recalled |

## 3. Frequency band and regulation — **must be settled before choosing the radio module**

| Point | Finding | Tag |
|---|---|---|
| LoRa Alliance regional table, Sri Lanka | Lists 433.05–434.79 MHz (EU433 plan), 868–869 MHz (no plan given) and 920–924 MHz (AS923-1 plan). | Confirmed-doc (RP002-1.0.3) |
| What that table is | An industry summary for LoRaWAN, **not** the regulation. It does not state Sri Lankan power limits, duty cycle, licensing or type-approval rules, and this project is not LoRaWAN. | — |
| TRCSL position | Not obtained. A TRCSL licensing page is referenced by others but its content was not verified. | To verify |
| Band → module | 433 MHz → RA-02 (SX1278) is suitable. 868 or 920–924 MHz → RA-02 **cannot** be used; a high-band module (e.g. SX1276-based RA-01H/RFM95W, or SX1262-based) is required. | Recalled |

**Actions (yours — I cannot do these):** obtain from TRCSL, in writing or from a published
schedule, for the band you intend to use: whether short-range/licence-exempt operation is permitted
for this purpose, maximum radiated power, any duty-cycle or channel restrictions, and whether
imported modules need type approval. Ask your supervisor whether the faculty already holds guidance
for student RF work. Record the answer in `research-decisions.md` RD-008. The firmware's airtime
budget and transmit power defaults will be set from it.

## 4. Power and antenna

| Point | Finding | Tag |
|---|---|---|
| Transmit current | SX127x at high power draws on the order of 100–120 mA peaks, on top of the MCU. | Recalled |
| Regulator | The board's 3.3 V regulator must supply MCU + radio peaks; small boards vary. Add bulk capacitance near the radio. | To verify per board |
| Phone as power source | Current available from a phone's USB port varies by model. | To verify by measurement |
| Standalone nodes | Relay nodes without a phone need a battery or power bank; many power banks switch off at low load. | Recalled |
| Antenna | Must match the band (a 433 MHz antenna is useless at 920 MHz) and the module's connector. **Never transmit without an antenna attached** — it can damage the power amplifier. | Recalled |
| Battery reporting | Only if the board has a battery-sense divider; otherwise the app shows no battery figure at all. | Design rule |
| Energy measurement | Needs an instrument: inline USB power meter (coarse), INA219/INA226 logger, or a power profiler. Choose and budget for one. | To decide |

## 5. Decisions to make before procurement

| # | Decision | Blocked by |
|---|---|---|
| H1 | Frequency band | TRCSL answer (§3) |
| H2 | Radio module (RA-02 vs high-band SX1276 vs SX1262) | H1, price, local availability |
| H3 | Exact ESP32-C3 board, native USB vs bridge | Schematic check, §1 bench test with one unit |
| H4 | Antennas and connectors/pigtails | H1, H2 |
| H5 | Power for standalone nodes | Measured current |
| H6 | Energy-measurement instrument | Budget |
| H7 | Number of nodes: 3 minimum; a 4th allows a 3-hop chain and a spare | Budget |
| H8 | Buy one node's parts first for the §1 bench test, or all at once | Lead time vs risk |

Recommended order: H1 → buy **one** board + **one** module → §1 and §2 bench checks → then the rest.

## References

- Espressif, *USB Serial/JTAG Controller Console* (ESP-IDF v5.5.1, ESP32-C3): https://docs.espressif.com/projects/esp-idf/en/v5.5.1/esp32c3/api-guides/usb-serial-jtag-console.html
- `usb_serial` Flutter plugin: https://pub.dev/packages/usb_serial
- LoRa Alliance, *RP002-1.0.3 LoRaWAN Regional Parameters*: https://lora-alliance.org/wp-content/uploads/2021/05/RP002-1.0.3-FINAL-1.pdf
- Meshtastic docs pull request on Sri Lanka regions (closed unmerged; shows the question is unsettled in that community too): https://github.com/meshtastic/meshtastic/pull/2730
- Semtech SX1276/77/78/79 datasheet and Ai-Thinker RA-02 specification — to be read for the purchased revision.
