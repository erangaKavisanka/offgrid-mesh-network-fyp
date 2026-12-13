import unittest
import uuid

import ecolink_ref as el

U = el.GOLDEN_UUID
LOC = {"lat": 6.9, "lon": 80.8, "accuracy": 12.0}


class Serial(unittest.TestCase):
    def test_round_trip_unicode_and_escaped_newline(self):
        msg = {"protocol_version": 1, "type": "TEXT", "payload": {"text": "ආයුබෝවන් \n ok"}}
        line = el.serial_encode(msg)
        self.assertEqual(line.count(b"\n"), 1)        # newline only as terminator
        self.assertEqual(el.serial_decode(line), msg)

    def test_log_lines_are_not_frames(self):
        self.assertIsNone(el.serial_decode(b"ESP-ROM:esp32c3-api1-20210207\r\n"))

    def test_rejects(self):
        for bad in (b"{not json}\n", b"[1]\n"[0:0] + b"{\"a\"\n"):
            with self.assertRaises(el.ProtocolError):
                el.serial_decode(bad)
        with self.assertRaises(el.ProtocolError):
            el.serial_encode({"payload": {"text": "a" * 600}})

    def test_limit_matches_the_app(self):
        self.assertEqual(el.SERIAL_MAX_LINE_BYTES, 512)


class Addresses(unittest.TestCase):
    def test_app_node_ids_map_to_24_bits(self):
        self.assertEqual(el.node_addr("ECO-1A2B3C"), 0x1A2B3C)
        self.assertEqual(el.node_id(0x1A2B3C), "ECO-1A2B3C")
        self.assertEqual(el.node_addr("BROADCAST"), el.BROADCAST_ADDR)

    def test_non_rf_ids_rejected(self):
        for bad in ("SIM-RELAY-B", "ECO-1a2b3c", "ECO-000000", "ECO-FFFFFF", "ECO-12345"):
            with self.assertRaises(el.ProtocolError):
                el.node_addr(bad)


class Rf(unittest.TestCase):
    def hdr(self, **kw):
        base = dict(type=el.TYPES["TEXT"], flags=el.FLAG_ACK_REQ, hop_initial=3, hop_remaining=3,
                    src=0x1A2B3C, dst=0x4D5E6F, last_hop=0x1A2B3C, msg_id=U, seq=1765609600)
        return el.RfHeader(**(base | kw))

    def test_header_length_and_round_trip(self):
        raw = self.hdr().pack()
        self.assertEqual(len(raw), el.RF_HEADER_LEN)
        self.assertEqual(el.RfHeader.unpack(raw), self.hdr())

    def test_golden_header(self):
        self.assertEqual(self.hdr().pack().hex(),
                         "1101333c2b1a6f5e4d3c2b1a3f9c2b7e1d2a4c3b9e8f0a1b2c3d4e5f80103d69")

    def test_relay_and_hop_count(self):
        h = self.hdr(hop_initial=1, hop_remaining=1)
        r = h.relayed_by(0xB2B2B2)
        self.assertEqual((r.hop_remaining, r.last_hop, r.hops_travelled), (0, 0xB2B2B2, 2))
        self.assertEqual((r.src, r.msg_id), (h.src, h.msg_id))       # dedup key unchanged
        self.assertIsNone(r.relayed_by(0x4D5E6F))

    def test_rejects(self):
        with self.assertRaises(el.ProtocolError):
            el.RfHeader.unpack(b"\x00" * 10)
        for index, value in ((0, 0x21), (2, 0x12)):
            bad = bytearray(self.hdr().pack()); bad[index] = value
            with self.assertRaises(el.ProtocolError):
                el.RfHeader.unpack(bytes(bad))
        with self.assertRaises(el.ProtocolError):
            el.RfHeader.unpack(self.hdr(src=el.BROADCAST_ADDR).pack())

    def test_text(self):
        self.assertEqual(el.parse_text_payload(el.text_payload(7, "hi ආ")), (7, "hi ආ", None))
        _, _, loc = el.parse_text_payload(el.text_payload(7, "hi", LOC))
        self.assertAlmostEqual(loc["lat"], 6.9) and self.assertEqual(loc["accuracy"], 12.0)
        el.text_payload(0, "a" * 160)
        for bad in ("", "a" * 161, "ආ" * 54):               # 54 x 3 = 162 bytes
            with self.assertRaises(el.ProtocolError):
                el.text_payload(0, bad)

    def test_sos(self):
        self.assertEqual(el.parse_sos_payload(el.sos_payload(5)), (5, None, None))
        created, loc, note = el.parse_sos_payload(el.sos_payload(5, {"lat": -1.5, "lon": 2.5}, "leg injury"))
        self.assertEqual((created, note), (5, "leg injury"))
        self.assertNotIn("accuracy", loc)
        with self.assertRaises(el.ProtocolError):
            el.sos_payload(5, note="x" * 61)

    def test_ack(self):
        self.assertEqual(el.parse_ack_payload(el.ack_payload("DELIVERED", U)), ("DELIVERED", U))
        with self.assertRaises(el.ProtocolError):
            el.parse_ack_payload(b"\x09" + U.bytes)

    def test_largest_packet_fits_lora(self):
        biggest = el.RF_HEADER_LEN + len(el.text_payload(0, "x" * el.RF_MAX_TEXT_BYTES, LOC))
        self.assertLessEqual(biggest, el.RF_MAX_PACKET)


class Airtime(unittest.TestCase):
    def test_hand_calculation_sf7(self):
        # 10 bytes, SF7: Tsym 1.024 ms, 8 + ceil(96/28) * 5 = 28 payload symbols
        self.assertAlmostEqual(el.lora_airtime_ms(10, 7), (12.25 + 28) * 1.024, places=6)

    def test_low_data_rate_optimisation_sf12(self):
        # 10 bytes, SF12, DE=1: 8 + ceil(76/40) * 5 = 18 payload symbols
        self.assertAlmostEqual(el.lora_airtime_ms(10, 12), (12.25 + 18) * 32.768, places=6)


if __name__ == "__main__":
    unittest.main()
