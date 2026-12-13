# Hardware day — from parts on the table to a real 3-node test

Plain steps, in order. Each step says what you should see. If you don't see it, stop and check
the "If it goes wrong" table at the end before going on.

**Words used here.** *Node* = one ESP32-C3 board with a LoRa radio. *Gateway* = a node plugged
into a phone. *Relay* = a node with no phone (powered by a power bank or a laptop).

---

## 0. Before the parts arrive (do this now)

1. Copy the files from `ecolink-fixes.zip` into your `offgrid-mesh-network-fyp` repo, then push.
   On GitHub, open **Actions**: the **firmware** workflow builds the ESP32 code for all three
   boards. **It must be green.** (It's the first real ESP32 compile; if it's red, give the error
   to Claude Code.) The **cloud** workflow must be green too.
2. In the **app** repo, give Claude Code the prompt in `docs/app-usb-transport-prompt.md`. It
   adds the real USB connection. When it reports `flutter test` and `flutter build apk --debug`
   passing, you commit.
3. Decide the band (433 MHz with RA-02, or 868/920 MHz with an SX1262 module): see
   `docs/hardware-integration.md`. **Buy one board + one radio first**, check it works (steps
   1–4), then buy the other two.

## 1. Parts (per node; you need 3)

| Part | Note |
|---|---|
| ESP32-C3 board with USB-C | Note whether the USB-C goes straight to the chip ("native USB", most SuperMini boards) or through a CH340/CP2102 chip. It decides the build env |
| LoRa module | RA-02 (SX1278, 433 MHz) or an SX1262 module for 868/920 MHz |
| Antenna for that band | **Never power the radio without the antenna connected** — it can destroy the transmitter |
| Jumper wires / breakout | RA-02 pads are 2 mm pitch: a breakout board makes wiring easy |
| USB-C OTG cable or adapter | Phone ↔ node. Test that the phone gives power through it |
| Power bank + cable | For the relay node |

## 2. Wire it (default pins — change `firmware/include/board_config.h` if yours differ)

| LoRa pin | ESP32-C3 GPIO |
|---|---|
| 3.3V | 3V3 |
| GND | GND |
| SCK | 4 |
| MISO | 5 |
| MOSI | 6 |
| NSS / CS | 7 |
| RST | 10 |
| DIO0 (SX1278) or DIO1 (SX1262) | 1 |
| BUSY (SX1262 only) | 3 |

Don't use GPIO 18/19 (USB) or 2, 8, 9 (boot pins). Power the radio from **3.3 V, never 5 V**.

## 3. Flash a node (laptop)

```bash
pip install platformio pyserial
cd offgrid-mesh-network-fyp/firmware
pio run -e c3_native_usb_sx1278 -t upload      # native-USB board + RA-02
#   c3_uart_bridge_sx1278 for a CH340/CP2102 board, c3_native_usb_sx1262 for SX1262
pio device monitor
```

**You should see:** `LoRa 433.0 MHz SF9 BW125000 10 dBm, radio ok`, then a line starting
`{"protocol_version":1,"type":"HELLO"...`. Type `!id` and press Enter: write the `own=ECO-......`
ID on a sticker on the board. Do the same for all three boards, with the **same env** for all.

If it says `RADIO FAULT`: wiring or pins (see the table at the end).

## 4. Two nodes, no phones (laptop only)

Plug node A and node B into the laptop (two USB ports, or one at a time is not enough — both must
be powered; node B can be on a power bank).

```bash
python tools/node_console.py <port of A> --as ECO-1A2B3C --log a.log
```

In a second terminal: `python tools/node_console.py <port of B> --as ECO-4D5E6F --log b.log`.
(`<port>` is `COM5` on Windows, `/dev/ttyACM0` on Linux, `/dev/cu.usbmodem…` on macOS;
`pio device list` shows them.)

In A's window type: `text ECO-4D5E6F hello`

**You should see:** in A: `ACK gateway`, then about 1 s later `ACK delivered ... from ECO-4D5E6F`.
In B: `TEXT from ECO-1A2B3C: 'hello'`. EVT lines show `RX ... rssi=-40 ...`.
Then in B type `sos test` — A shows `SOS from ECO-4D5E6F`, B shows `ACK propagated nodes_reached=1`.

Keep the boards at least 1–2 m apart: radios right next to each other can overload.

## 5. Phone + node

1. Install the app (debug APK from step 0) on both phones.
2. Plug node A into phone A with the OTG cable. Android asks to allow the app to use the USB
   device: tap **OK** (tick "always").
3. **You should see:** the app shows the gateway connected, and node A (role gateway) in
   Devices. Node B appears within about a minute (from its beacon) with a signal strength.
4. Plug node C into phone C the same way. Send a message from phone A to phone C: one tick
   (sent to gateway), then delivered. Raise an SOS on phone C: phone A shows it, phone C shows it
   reached the other nodes.

## 6. The 3-node relay test

Phone A + node A ··· node B (relay) ··· node C + phone C, placed so A **cannot** hear C directly
but both hear B (different floors, or a long corridor with walls; lower TX power in
`board_config.h` if needed, same for all nodes).

1. Relay B: power bank, or laptop with `python tools/node_console.py <port> --listen --log relay.log`.
2. Check that A really can't hear C: switch B off, send A → C. It must **not** be delivered
   (the app keeps it at "sent to gateway" after the retries).
3. Switch B on and send again. **You should see** it delivered, and in phone C's device log the
   RX line shows `hops=2` (two transmissions: A, then B).
4. Repeat for SOS.

Export the device logs from both phones (Devices → Device log → Export) and keep `relay.log`.
These are the raw data for the experiments in `docs/experimental-methodology.md`.

## 7. Cloud (one time, then one command)

One-time setup on the laptop: an AWS account, AWS CLI (`aws configure`, region `ap-south-1`),
Node.js, Python 3.12+, and:

```bash
npm install -g aws-cdk
cd offgrid-mesh-network-fyp/cloud
pip install -e "lambda[local]" -r infra/requirements.txt
cd infra && cdk bootstrap && cd ..
```

Then, every time:

```bash
python tasks.py aws deploy     # builds everything (about 10 min the first time); confirm the IAM changes
python tasks.py aws check      # wait ~5 min after deploy first; must end with CHECK PASSED
python tasks.py aws outputs    # prints the --dart-define values for the app + the Grafana command
```

Build the app with those values (`flutter build apk --debug --dart-define=... (all four)`),
install it on both phones, give the phones internet: queued items upload and the app shows them
synced. Open Grafana with the tunnel command from `outputs` → http://localhost:3000.

Cost: about US$0.50 per day while it is deployed. Between test days: `python tasks.py aws destroy`
(keeps the database volume) and deploy again later.

## 8. Real testing for the paper

Follow `docs/experimental-methodology.md`. The simulated runs and `check` commands are only
plumbing checks: **never report their numbers as results.** Report only what the real nodes
logged.

---

## If it goes wrong

| What you see | Most likely cause | Do this |
|---|---|---|
| `RADIO FAULT: RadioLib error -2` | Radio not answering on SPI | Check 3.3 V/GND, SCK/MISO/MOSI/NSS pins; pins in `board_config.h` match the wiring |
| Boot loops / resets when transmitting | Power dip at TX | Shorter/thicker power wires, 100 µF capacitor across the radio's 3.3 V, lower `ECOLINK_TX_DBM` |
| Nothing received between nodes | Different settings, or no antenna | Same env/frequency/SF on all; antennas on; 1–2 m apart; check `!stats` rx counts |
| Phone doesn't see the node | OTG not working, or permission refused | Try another OTG cable; replug and tap OK; check the board's VID:PID is in the app's list |
| Board restarts when the app connects | DTR/RTS reset wiring on bridge boards | Tell Claude Code to flip the DTR/RTS setting in the USB transport |
| App shows "No EcoLink firmware answered" | Wrong firmware, or baud | Re-flash; baud is 115200 |
| `ERROR AIRTIME_LIMIT` | Hourly airtime budget used | Expected protection; raise `ECOLINK_DUTY_PERMILLE` only within the legal limit |
| Message stays "sent to gateway" | Recipient's phone not plugged in, or out of range | Delivery is confirmed only by the recipient's node with its phone attached |
| `aws check` fails right after deploy | Host still starting MySQL | Wait 5 min, run again |
