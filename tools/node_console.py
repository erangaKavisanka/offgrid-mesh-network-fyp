"""Talk to an EcoLink node from a laptop, acting as its phone (or just record its log).

    pip install pyserial
    python tools/node_console.py COM5                      # Windows
    python tools/node_console.py /dev/ttyACM0 --as ECO-1A2B3C --log node-a.log

Then type:
    text ECO-4D5E6F Hello there      send a message (as the app would)
    sos [note]                       raise an SOS
    hello                            ask the node to introduce itself again
    !stats  !id  !forget-phone       commands for the node itself
    quit

Every line from the node is printed (and, with --log, saved with the laptop's UTC time):
protocol messages are summarised, EVT lines are the radio log used for the experiments.
"""
from __future__ import annotations

import argparse
import json
import sys
import threading
import uuid
from datetime import UTC, datetime
from itertools import count

import serial  # pyserial

_seq = count(int(datetime.now(UTC).timestamp()))


def now_iso() -> str:
    return datetime.now(UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def message(kind: str, source: str, destination: str, payload: dict,
            message_id: str | None = None, hop_limit: int = 4) -> str:
    """One protocol line exactly as the app builds it (docs/protocol.md section 2.2)."""
    return json.dumps({
        "protocol_version": 1, "type": kind, "message_id": message_id or str(uuid.uuid4()),
        "source_id": source, "destination_id": destination, "sequence_number": next(_seq),
        "hop_limit": hop_limit, "created_at": now_iso(), "payload": payload,
    }, separators=(",", ":"), ensure_ascii=False)


def command_to_line(command: str, phone_id: str) -> str | None:
    """What to send for one typed command; None if it is not a command."""
    word, _, rest = command.strip().partition(" ")
    if word == "hello":
        return message("HELLO", phone_id, "BROADCAST", {"name": "Laptop", "role": "traveller"})
    if word == "text":
        destination, _, text = rest.partition(" ")
        if not destination or not text:
            return None
        return message("TEXT", phone_id, destination, {"text": text})
    if word == "sos":
        sos_id = str(uuid.uuid4())
        payload = {"sos_id": sos_id} | ({"note": rest} if rest else {})
        return message("SOS", phone_id, "BROADCAST", payload, message_id=sos_id)
    if word.startswith("!"):
        return command.strip()
    return None


def describe(line: str) -> str:
    """A short human-readable form of a line from the node."""
    if not line.startswith("{"):
        return line
    try:
        m = json.loads(line)
    except json.JSONDecodeError:
        return f"(bad JSON) {line}"
    p = m.get("payload", {})
    kind, source = m.get("type"), m.get("source_id")
    if kind == "ACK":
        extra = f" nodes_reached={p['nodes_reached']}" if "nodes_reached" in p else ""
        return f"<< ACK {p.get('stage')} for {str(p.get('ack_for'))[:8]} from {source}{extra}"
    if kind == "ERROR":
        return f"<< ERROR {p.get('code')} for {str(p.get('ref'))[:8]}: {p.get('detail')}"
    if kind == "TEXT":
        return f"<< TEXT from {source}: {p.get('text')!r} (hops left {m.get('hop_limit')})"
    if kind == "SOS":
        return f"<< SOS from {source} at {p.get('location')} note={p.get('note')!r}"
    return f"<< {kind} {source} {json.dumps(p, ensure_ascii=False)}"


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("port")
    parser.add_argument("--as", dest="phone_id", default="ECO-1A2B3C",
                        help="node ID this laptop pretends to be (default ECO-1A2B3C)")
    parser.add_argument("--log", help="append every line from the node to this file")
    parser.add_argument("--listen", action="store_true",
                        help="only record (for a relay node): do not send HELLO")
    args = parser.parse_args()

    port = serial.Serial(args.port, 115200, timeout=0.2, dsrdtr=False, rtscts=False)
    port.rts = False   # do not hold the board in reset
    port.dtr = True
    log = open(args.log, "a", encoding="utf-8") if args.log else None
    stop = threading.Event()

    def reader() -> None:
        buf = b""
        while not stop.is_set():
            buf += port.read(512)
            while b"\n" in buf:
                raw, buf = buf.split(b"\n", 1)
                line = raw.decode("utf-8", "replace").rstrip("\r")
                if log:
                    log.write(f"{now_iso()} {line}\n")
                    log.flush()
                print(describe(line), flush=True)

    threading.Thread(target=reader, daemon=True).start()
    if not args.listen:
        port.write((command_to_line("hello", args.phone_id) + "\n").encode())
    print(f"Connected to {args.port} as {args.phone_id}. Type 'text <ID> <message>', 'sos', 'quit'.")
    try:
        for typed in sys.stdin:
            if typed.strip() == "quit":
                break
            line = command_to_line(typed, args.phone_id)
            if line is None:
                print("?  text <ECO-XXXXXX> <message> | sos [note] | hello | !stats | !id | quit")
                continue
            port.write((line + "\n").encode())
            print(">> " + (line if line.startswith("!") else describe(line).replace("<< ", "")))
    except KeyboardInterrupt:
        pass
    finally:
        stop.set()
        port.close()


if __name__ == "__main__":
    main()
