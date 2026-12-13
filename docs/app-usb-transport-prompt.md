# Claude Code prompt — real USB connection to the EcoLink node

Paste everything below the line into Claude Code, opened in the **mobile app** repository.
Have the `offgrid-mesh-network-fyp` repository checked out next to it (Claude Code reads the
firmware's spec and test transcripts from there).

---

Read these first, in this order, and treat them as the specification:

1. `../offgrid-mesh-network-fyp/docs/protocol.md` — §1 (node identity), §2 (USB link), §3.7
   (firmware details). The firmware in `../offgrid-mesh-network-fyp/firmware/` implements it.
2. `../offgrid-mesh-network-fyp/firmware/test/host/fixtures/node_to_phone_A.txt` and
   `node_to_phone_C.txt` — the exact lines the firmware writes to a phone in a 3-node test
   (phone A sends a TEXT to phone C and gets `ACK gateway` then `ACK delivered`; phone C raises an
   SOS that reaches phone A; `EVT ...` lines are device logs). They are produced by the firmware's
   own host tests, so they are the ground truth for what arrives on the USB port.
3. This app's `lib/features/devices/domain/device_transport.dart`,
   `lib/data/services/simulated_device_transport.dart`, `lib/data/services/gateway_coordinator.dart`,
   `lib/core/protocol/`, `lib/app/providers.dart`, and `pubspec.yaml`. Use the code as it is now
   in this repository, not as described here, wherever they differ.

## Goal

Replace the simulator with a real USB serial connection to the EcoLink node (ESP32-C3 + LoRa)
when one is plugged into the phone, without touching messaging/SOS logic above
`DeviceTransport`. Android only; other platforms keep the simulator.

## What to build

1. **`UsbSerialDeviceTransport implements DeviceTransport`** (`isSimulated == false`) using the
   `usb_serial` package, behind a small interface (e.g. `SerialPortIO`: open, write bytes, byte
   stream, close) so tests can use a fake port.
   - Supported devices (VID:PID): Espressif native USB `303A:1001`, CP210x `10C4:EA60`,
     CH340 `1A86:7523`, CH343 `1A86:55D4`, FTDI `0403:6001`.
   - 115200 baud, 8N1. Set DTR on and RTS off (on boards with auto-reset wiring this avoids
     resetting the board when the port opens); make both easy to change, because this must be
     confirmed on the real board.
   - **Framing:** buffer incoming bytes; split on `\n`; strip `\r`. Lines that start with `{` →
     `ProtocolMessage.fromEncodedJson` → `incomingEvents`; a parse/validation failure is logged as
     a warning and dropped. Lines that do **not** start with `{` are device logs (boot text,
     `EVT ...` lines). Drop any line longer than 600 bytes without a newline.
   - **Writing:** `message.toEncodedJson()` + `\n`, one write at a time (serialise writes), and
     keep the existing 512-byte check.
   - **Handshake:** after opening the port, send a `HELLO` from the phone built with the existing
     `ProtocolFactory.hello(destinationId: 'BROADCAST', name: <device or user name>, role:
     'traveller')`. The node answers with its own `HELLO` (role `gateway`) and `STATUS`. Only
     emit `TransportConnectionState.connected` after the node's `HELLO` has been passed to
     `incomingEvents` (the coordinator must know the gateway before the queue flush produces
     ACKs). If no `HELLO` arrives within 5 s, close the port and emit `error` with the message
     "No EcoLink firmware answered on this USB device".
   - `getStatus()` sends the phone `HELLO` again (the node answers with `HELLO` + `STATUS`).
   - **Attach/detach:** listen to the USB attach/detach events. On detach (or a read/write error):
     close the port and emit `disconnected`. On attach of a supported device: request permission
     if needed and connect automatically.
   - Android manifest: an `android.hardware.usb.action.USB_DEVICE_ATTACHED` intent filter with
     `res/xml/device_filter.xml` listing the VID/PIDs above, so plugging the node in opens the app
     and the permission can be remembered.

2. **Device log for the experiments.** Keep the last 500 log lines in memory and append every
   log line, prefixed with the phone's UTC time in ISO-8601 with milliseconds, to
   `device-log.txt` in the app's documents directory (rotate to `device-log.1.txt` at 5 MB).
   These `EVT` lines (TX/RX with RSSI, SNR, hop counts, airtime) are raw experiment data.
   On the Devices screen add "Device log" (shows the recent lines) with an "Export" action using
   the platform share sheet. Do **not** write log lines to the app database.

3. **Choosing the transport.** A persisted setting "Use simulator" (Settings, or the Devices
   screen): default **off on Android**, on elsewhere. `deviceTransportProvider` returns the USB
   transport when it is off. Everything the simulator produces must stay labelled as simulated,
   as today. On the Devices screen, when the USB transport has no device, show "Plug the EcoLink
   node into this phone with a USB-C OTG cable" instead of an error.

4. **Build fix.** Apply the `usb_serial` Android build fix in this repository (you applied it
   earlier only in a scratch copy, so check what was needed there, e.g. the missing Gradle
   `namespace` for current Android Gradle Plugin), so that `flutter build apk --debug` succeeds
   from a clean checkout.

## Tests (no hardware needed)

With the fake `SerialPortIO`:

- Lines split across chunks, several lines in one chunk, `\r\n`, an over-long line, malformed
  JSON, and non-JSON log lines (logged, not parsed).
- Phone `HELLO` is the first thing written after opening; `connected` only after the node's
  `HELLO`; 5 s without it → `error`, port closed.
- Every write ends with exactly one `\n`.
- Detach → `disconnected`; attach → reconnect.
- **Transcript replay:** feed `node_to_phone_A.txt` line by line into the transport wired to the
  real `GatewayCoordinator` and services, with the app's node ID set to `ECO-1A2B3C` and an
  outgoing message `3f9c2b7e-1d2a-4c3b-9e8f-0a1b2c3d4e5f` to `ECO-4D5E6F` already in the
  database. Expect: the gateway node `ECO-A00001` is recorded with role gateway; the message ends
  `delivered`; neighbour `ECO-B00001` is listed with RSSI −90; a remote SOS
  `9b2d7c41-5e3a-4f8b-a1c6-2d4e6f8a0b1c` from `ECO-4D5E6F` is stored; no line was rejected
  (check the app's warning log). Do the same for `node_to_phone_C.txt` from phone C's side
  (`ECO-4D5E6F`, with its own SOS already in the database): the message from `ECO-1A2B3C` is
  received, and the SOS becomes `propagated` with `nodes_reached` 2.
  If any line is rejected, report the line and the app's reason instead of changing the
  firmware's format.

## Constraints

- Do not change the wire protocol or the cloud upload code.
- Keep the code simple and modern Dart; no new state-management libraries.
- Do **not** commit anything. Finish with verification: `flutter analyze` (no issues),
  `flutter test` (all pass, with the count), `flutter build apk --debug` (succeeds), and a short
  report: files changed, how to switch between simulator and USB, and anything that can only
  be confirmed on the real board (DTR/RTS reset behaviour, power draw, which board VID/PID).
