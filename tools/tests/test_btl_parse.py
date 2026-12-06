import struct
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import btl_parse


def fixture(kind, payload, *, event_type):
    track = (1, 1, 2, 0) if kind == "chara" else (4, 3, 2, 0)
    descriptors = struct.pack("<8I", *track, 0xFFFFFFFF, 1, 0, 16)
    cells = struct.pack("<4I", 1, 0, 0, 0)
    records = struct.pack("<IIHHI", 20, 60, event_type, len(payload), 0) + payload
    path = f"data\\live\\1234\\timeline\\{kind}\\sample.btl\0".encode("ascii")
    source_offset = btl_parse.HEADER.size + len(descriptors) + len(cells) + len(records)
    header = struct.pack("<4s5I", b"BTL\0", 2, 2, 1, 1, source_offset - 20)
    return header + descriptors + cells + records + path


class BTLBTests(unittest.TestCase):
    def test_chara_preserves_facial_source_fields_and_cell_edges(self):
        payload = struct.pack("<IBBHf", 75, 99, 6, 24, 0.25)
        report = btl_parse.parse_btlb(fixture("chara", payload, event_type=10))
        self.assertEqual(report["timeline_kind"], "chara")
        event, = report["events"]
        self.assertEqual((event["start_frame"], event["duration_frames"]), (20, 60))
        self.assertEqual(event["payload_hex"], payload.hex())
        self.assertEqual(event["facial_fields"], {
            "preset_id": 75, "weight_percent": 99,
            "field_u8": 6, "field_u16": 24, "field_f32": 0.25,
        })
        self.assertEqual(report["tracks"][0]["cells"], [
            {"edge": 1, "event_offset": 0}, {"edge": 0, "event_offset": 0},
        ])

    def test_stage_preserves_unknown_event_and_rejects_wrong_kind(self):
        raw = fixture("stage", b"\x01\x02\x03", event_type=299)
        event, = btl_parse.parse_btlb(raw)["events"]
        self.assertEqual((event["type"], event["payload_hex"]), (299, "010203"))
        self.assertNotIn("facial_fields", event)
        with self.assertRaisesRegex(ValueError, "requested kind"):
            btl_parse.parse_btlb(raw, "chara")

    def test_invalid_cell_range_event_reference_and_edge(self):
        raw = fixture("stage", b"", event_type=50)
        for name, offset, new_value, error in (
                ("range", 36, 8, "cell range"),
                ("reference", 60, 2, "invalid edge or event offset"),
                ("duplicate", 64, 1, "repeats an event edge")):
            with self.subTest(name=name):
                data = bytearray(raw)
                struct.pack_into("<I", data, offset, new_value)
                with self.assertRaisesRegex(ValueError, error):
                    btl_parse.parse_btlb(bytes(data))

    def test_truncated_header_and_payload(self):
        raw = fixture("stage", b"\x01", event_type=50)
        with self.assertRaisesRegex(ValueError, "too short"):
            btl_parse.parse_btlb(raw[:14])
        data = bytearray(raw)
        struct.pack_into("<H", data, 82, 8)
        with self.assertRaisesRegex(ValueError, "truncated event payload"):
            btl_parse.parse_btlb(bytes(data))


if __name__ == "__main__":
    unittest.main()
