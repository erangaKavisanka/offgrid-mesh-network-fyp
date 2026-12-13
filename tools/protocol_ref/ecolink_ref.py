"""EcoLink protocol v1 -- executable reference (see docs/protocol.md).

A small, dependency-free model of the wire formats, so the Flutter app and the
ESP32 firmware can be checked against the same golden vectors (vectors.txt).

  * USB serial (app <-> attached node): one JSON object per line, as the app sends it
  * RF packet (node <-> node): 32-byte binary header + TEXT / SOS / ACK / BEACON payloads
  * LoRa time on air (Semtech SX127x datasheet formula)
"""
from __future__ import annotations

import json
import math
import re
import struct
import uuid
from dataclasses import dataclass

PROTOCOL_VERSION = 1

# ---------------------------------------------------------------- USB serial
SERIAL_MAX_LINE_BYTES = 512          # the app's AppConstants.maxMessageBytes (JSON, no newline)


class ProtocolError(ValueError):
    pass


def serial_encode(message: dict) -> bytes:
    """One app protocol message -> one line (UTF-8 JSON + newline)."""
    body = json.dumps(message, separators=(",", ":"), ensure_ascii=False).encode()
    if len(body) > SERIAL_MAX_LINE_BYTES:
        raise ProtocolError(f"message is {len(body)} bytes; limit {SERIAL_MAX_LINE_BYTES}")
    return body + b"\n"


def serial_decode(line: bytes) -> dict | None:
    """A received line -> message dict; None for a non-protocol line (boot/log output).

    Lines that do not start with '{' are device logs: show them in diagnostics only.
    """
    line = line.rstrip(b"\r\n")
    if not line.startswith(b"{"):
        return None
    if len(line) > SERIAL_MAX_LINE_BYTES:
        raise ProtocolError("line too long")
    try:
        message = json.loads(line.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as e:
        raise ProtocolError("bad JSON") from e
    if not isinstance(message, dict):
        raise ProtocolError("line must be a JSON object")
    return message


# ---------------------------------------------------------------- addresses
NODE_ID_RE = re.compile(r"^ECO-([0-9A-F]{6})$")
BROADCAST_ADDR = 0xFFFFFF
BROADCAST_ID = "BROADCAST"


def node_addr(node_id: str) -> int:
    """'ECO-1A2B3C' -> 0x1A2B3C; 'BROADCAST' -> 0xFFFFFF."""
    if node_id == BROADCAST_ID:
        return BROADCAST_ADDR
    match = NODE_ID_RE.match(node_id)
    if not match:
        raise ProtocolError(f"not an RF-addressable node ID: {node_id!r}")
    addr = int(match.group(1), 16)
    if addr in (0, BROADCAST_ADDR):
        raise ProtocolError("reserved node address")
    return addr


def node_id(addr: int) -> str:
    return BROADCAST_ID if addr == BROADCAST_ADDR else f"ECO-{addr:06X}"


# ---------------------------------------------------------------- RF packet
TYPES = {"TEXT": 1, "SOS": 2, "ACK": 3, "BEACON": 4}
TYPE_NAMES = {v: k for k, v in TYPES.items()}
FLAG_ACK_REQ, FLAG_PRIORITY = 0x01, 0x02
FLAG_ATTEMPT_SHIFT, FLAG_ATTEMPT_MASK = 2, 0x0C      # origin retransmission 0..3
RF_HEADER_LEN = 32
RF_MAX_PACKET = 255
RF_MAX_TEXT_BYTES = 160
RF_MAX_NOTE_BYTES = 60
NO_ACCURACY = 0xFFFF


def _u24(value: int) -> bytes:
    return value.to_bytes(3, "little")


@dataclass(frozen=True)
class RfHeader:
    type: int
    flags: int
    hop_initial: int        # 0..15, set by the origin node
    hop_remaining: int      # decremented by each relay
    src: int                # origin address (24-bit)
    dst: int                # destination address or BROADCAST_ADDR
    last_hop: int           # node that made this transmission
    msg_id: uuid.UUID       # the app's message / SOS UUID; (src, msg_id) is the dedup key
    seq: int                # the app's sequence_number (u32); loss accounting only
    version: int = PROTOCOL_VERSION

    def pack(self) -> bytes:
        if self.type not in TYPE_NAMES:
            raise ProtocolError("unknown type")
        if not 0 <= self.hop_remaining <= self.hop_initial <= 15:
            raise ProtocolError("hop fields out of range")
        return (bytes([(self.version << 4) | self.type, self.flags,
                       (self.hop_initial << 4) | self.hop_remaining])
                + _u24(self.src) + _u24(self.dst) + _u24(self.last_hop)
                + self.msg_id.bytes + struct.pack("<I", self.seq))

    @staticmethod
    def unpack(buf: bytes) -> RfHeader:
        if len(buf) < RF_HEADER_LEN:
            raise ProtocolError("packet shorter than header")
        version, typ = buf[0] >> 4, buf[0] & 0x0F
        if version != PROTOCOL_VERSION:
            raise ProtocolError(f"unsupported version {version}")
        if typ not in TYPE_NAMES:
            raise ProtocolError(f"unknown type {typ}")
        hop_initial, hop_remaining = buf[2] >> 4, buf[2] & 0x0F
        if hop_remaining > hop_initial:
            raise ProtocolError("hop_remaining > hop_initial")
        src = int.from_bytes(buf[3:6], "little")
        if src in (0, BROADCAST_ADDR):
            raise ProtocolError("invalid source address")
        return RfHeader(typ, buf[1], hop_initial, hop_remaining, src,
                        int.from_bytes(buf[6:9], "little"), int.from_bytes(buf[9:12], "little"),
                        uuid.UUID(bytes=bytes(buf[12:28])),
                        struct.unpack("<I", buf[28:32])[0], version)

    @property
    def hops_travelled(self) -> int:
        """RF transmissions this copy has undergone when received."""
        return self.hop_initial - self.hop_remaining + 1

    def relayed_by(self, relay: int) -> RfHeader | None:
        """Header a relay would transmit, or None when the hop limit is used up."""
        if self.hop_remaining == 0:
            return None
        return RfHeader(self.type, self.flags, self.hop_initial, self.hop_remaining - 1, self.src,
                        self.dst, relay, self.msg_id, self.seq, self.version)


# Location block: lat i32 (deg x 1e7), lon i32 (deg x 1e7), accuracy u16 (metres, FFFF unknown)
def _pack_location(loc: dict | None) -> tuple[int, bytes]:
    if loc is None:
        return 0, b""
    lat, lon = round(loc["lat"] * 1e7), round(loc["lon"] * 1e7)
    if not (-900_000_000 <= lat <= 900_000_000 and -1_800_000_000 <= lon <= 1_800_000_000):
        raise ProtocolError("coordinates out of range")
    acc = loc.get("accuracy")
    acc_m = NO_ACCURACY if acc is None else min(round(acc), NO_ACCURACY - 1)
    return 1, struct.pack("<iiH", lat, lon, acc_m)


def _unpack_location(buf: bytes) -> dict:
    lat, lon, acc = struct.unpack("<iiH", buf[:10])
    loc = {"lat": lat / 1e7, "lon": lon / 1e7}
    if acc != NO_ACCURACY:
        loc["accuracy"] = float(acc)
    return loc


def text_payload(created_at: int, text: str, location: dict | None = None) -> bytes:
    """created_at u32 (Unix s) + flags u8 (bit0 location) + [location 10] + UTF-8 text."""
    raw = text.encode("utf-8")
    if not 1 <= len(raw) <= RF_MAX_TEXT_BYTES:
        raise ProtocolError(f"text must be 1-{RF_MAX_TEXT_BYTES} UTF-8 bytes, got {len(raw)}")
    has_loc, loc = _pack_location(location)
    return struct.pack("<IB", created_at, has_loc) + loc + raw


def parse_text_payload(p: bytes) -> tuple[int, str, dict | None]:
    if len(p) < 6:
        raise ProtocolError("TEXT payload too short")
    created_at, flags = struct.unpack("<IB", p[:5])
    rest, location = p[5:], None
    if flags & 1:
        location, rest = _unpack_location(rest), rest[10:]
    try:
        text = rest.decode("utf-8")
    except UnicodeDecodeError as e:
        raise ProtocolError("TEXT is not valid UTF-8") from e
    if not 1 <= len(rest) <= RF_MAX_TEXT_BYTES:
        raise ProtocolError("bad TEXT length")
    return created_at, text, location


def sos_payload(created_at: int, location: dict | None = None, note: str | None = None) -> bytes:
    """created_at u32 + flags u8 (bit0 location, bit1 note) + [location 10] + [note UTF-8]."""
    has_loc, loc = _pack_location(location)
    raw_note = (note or "").encode("utf-8")
    if len(raw_note) > RF_MAX_NOTE_BYTES:
        raise ProtocolError(f"note must be at most {RF_MAX_NOTE_BYTES} UTF-8 bytes")
    flags = has_loc | (2 if raw_note else 0)
    return struct.pack("<IB", created_at, flags) + loc + raw_note


def parse_sos_payload(p: bytes) -> tuple[int, dict | None, str | None]:
    if len(p) < 5:
        raise ProtocolError("SOS payload too short")
    created_at, flags = struct.unpack("<IB", p[:5])
    rest, location = p[5:], None
    if flags & 1:
        location, rest = _unpack_location(rest), rest[10:]
    note = rest.decode("utf-8") if flags & 2 else None
    return created_at, location, note


ACK_KINDS = {"DELIVERED": 1, "SOS_RECEIVED": 2}


def ack_payload(kind: str, ref: uuid.UUID) -> bytes:
    """kind u8 + referenced message/SOS UUID (16). Sent to the origin node, never acknowledged."""
    return bytes([ACK_KINDS[kind]]) + ref.bytes


def parse_ack_payload(p: bytes) -> tuple[str, uuid.UUID]:
    if len(p) != 17 or p[0] not in ACK_KINDS.values():
        raise ProtocolError("bad ACK payload")
    return {v: k for k, v in ACK_KINDS.items()}[p[0]], uuid.UUID(bytes=bytes(p[1:]))


# ---------------------------------------------------------------- LoRa airtime
def lora_airtime_ms(payload_len: int, sf: int, bw_hz: int = 125_000, cr: int = 1,
                    preamble: int = 8, explicit_header: bool = True, crc: bool = True) -> float:
    """Time on air in ms (cr: 1 -> 4/5 ... 4 -> 4/8). Low-data-rate optimisation is enabled
    when the symbol time exceeds 16 ms, as the datasheet requires."""
    t_sym = (2 ** sf) / bw_hz * 1000.0
    de = 1 if t_sym > 16.0 else 0
    ih = 0 if explicit_header else 1
    num = 8 * payload_len - 4 * sf + 28 + (16 if crc else 0) - 20 * ih
    n_payload = 8 + max(math.ceil(num / (4 * (sf - 2 * de))) * (cr + 4), 0)
    return (preamble + 4.25 + n_payload) * t_sym


GOLDEN_UUID = uuid.UUID("3f9c2b7e-1d2a-4c3b-9e8f-0a1b2c3d4e5f")

if __name__ == "__main__":
    loc = {"lat": 6.9, "lon": 80.8, "accuracy": 12.0}
    sizes = {"ACK": RF_HEADER_LEN + 17,
             "SOS + location": RF_HEADER_LEN + len(sos_payload(0, loc)),
             "TEXT 20 B": RF_HEADER_LEN + len(text_payload(0, "x" * 20)),
             f"TEXT {RF_MAX_TEXT_BYTES} B + location": RF_HEADER_LEN + len(text_payload(0, "x" * RF_MAX_TEXT_BYTES, loc))}
    print("Time on air (ms), BW 125 kHz, CR 4/5, preamble 8, explicit header, CRC on")
    print(f"{'packet':<24}{'bytes':>6}" + "".join(f"{'SF' + str(s):>9}" for s in (7, 9, 10, 12)))
    for name, n in sizes.items():
        print(f"{name:<24}{n:>6}" + "".join(f"{lora_airtime_ms(n, s):>9.0f}" for s in (7, 9, 10, 12)))

    header = RfHeader(TYPES["TEXT"], FLAG_ACK_REQ, 3, 3, node_addr("ECO-1A2B3C"),
                      node_addr("ECO-4D5E6F"), node_addr("ECO-1A2B3C"), GOLDEN_UUID, 1765609600)
    packet = header.pack() + text_payload(1765609600, "Hello")
    print("\nGolden TEXT packet :", packet.hex())
    print("Golden serial line :", serial_encode({
        "protocol_version": 1, "type": "TEXT", "message_id": str(GOLDEN_UUID),
        "source_id": "ECO-1A2B3C", "destination_id": "ECO-4D5E6F", "sequence_number": 1765609600,
        "hop_limit": 4, "created_at": "2025-12-13T07:06:40.000Z", "payload": {"text": "Hello"}}).decode().rstrip())
