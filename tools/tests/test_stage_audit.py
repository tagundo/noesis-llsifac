"""Check stage source provenance without any game installation."""

from hashlib import sha256
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from btl_parse import CELL, DESCRIPTOR, EVENT, HEADER
from sifac_stage_audit import SCHEMA, audit_stage


def stage_timeline(group_payload=b"\x02\0\0\0"):
    source = b"data/live/0123/timeline/stage/scene_stage_0123_00.btl\0"
    rows = []
    offsets = []
    offset = 0
    for start, duration, opcode, payload in ((12, 35, 299, group_payload),
                                              (30, 11, 50, b"\xd3\x02"),
                                              (6, 4, 299, b"\x04\0\0\0")):
        data = EVENT.pack(start, duration, opcode, len(payload), 0) + payload
        rows.append(data)
        offsets.append(offset)
        offset += len(data)
    descriptors = DESCRIPTOR.pack(3, 1, 4, 0) + DESCRIPTOR.pack(3, 2, 2, 4 * CELL.size)
    cells = b"".join(CELL.pack(edge, offset) for offset in offsets for edge in (1, 0))
    table = descriptors + cells + b"".join(rows)
    header = HEADER.pack(b"BTL\0", 2, 6, 3, 1, HEADER.size + len(table) - 20)
    return header + table + source


class StageAuditTests(unittest.TestCase):
    def test_reads_stage_frame_ranges_group_selectors_and_original_bytes(self):
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            stage = root / "scene_stage_0123_00.btlb"
            data = stage_timeline()
            stage.write_bytes(data)
            gmk = root / "gimmick_data.gmk"
            gmk.write_bytes(b"authored gimmicks")
            prop = root / "source-prop.pac"
            prop_data = b"authored prop" * 12000
            prop.write_bytes(prop_data)

            result = audit_stage(stage, gimmicks=gmk, props=[prop], source_fps=59.94)
            self.assertEqual(result["schema"], SCHEMA)
            self.assertEqual(result["mode"], "port")
            self.assertFalse(result["nativeVerified"])
            self.assertEqual(result["issues"], [])
            self.assertEqual(result["clock"], {"unit": "source_frames", "fps": 59.94})
            self.assertEqual(result["inputs"]["timeline"], {"name": stage.name, "bytes": len(data),
                                                            "sha256": sha256(data).hexdigest()})
            self.assertEqual(result["inputs"]["gimmicks"]["sha256"], sha256(gmk.read_bytes()).hexdigest())
            self.assertEqual(result["inputs"]["props"], [{"name": prop.name, "bytes": len(prop_data),
                                                         "sha256": sha256(prop_data).hexdigest()}])

        timeline = result["timeline"]
        self.assertEqual(timeline["opcode_counts"], [{"opcode": 50, "count": 1}, {"opcode": 299, "count": 2}])
        self.assertEqual([(t["track_index"], t["first_frame"], t["end_frame"]) for t in timeline["tracks"]],
                         [(1, 12, 47), (2, 6, 10)])
        self.assertEqual([(g["group"], g["start_frame"], g["duration_frames"], g["ordinary"])
                          for g in timeline["cue_groups"]], [(2, 12, 35, True), (4, 6, 4, False)])
        self.assertEqual(timeline["event_records"][1]["payload_hex"], "d302")

    def test_keeps_stock_intent_and_bad_optional_inputs_separate_from_other_mv_work(self):
        stock = audit_stage(mode="stock")
        self.assertEqual(stock["mode"], "stock")
        self.assertEqual(stock["issues"], [])
        self.assertFalse(stock["nativeVerified"])
        self.assertIsNone(stock["timeline"])
        self.assertEqual(audit_stage()["issues"][0]["role"], "timeline")
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            short = root / "bad.btlb"
            short.write_bytes(b"BTL\0")
            broken = audit_stage(short, lighting=root / "missing.lgt")
        self.assertIsNone(broken["timeline"])
        self.assertEqual(broken["inputs"]["timeline"]["sha256"], sha256(b"BTL\0").hexdigest())
        self.assertEqual([issue["role"] for issue in broken["issues"]], ["timeline", "lighting"])
        self.assertFalse(broken["nativeVerified"])

    def test_unrecognized_ordinary_group_payload_keeps_the_raw_stage_record(self):
        with TemporaryDirectory() as temporary:
            stage = Path(temporary) / "stage.btlb"
            stage.write_bytes(stage_timeline(b"\x02\x03"))
            result = audit_stage(stage)
            stock = audit_stage(stage, mode="stock")

        self.assertEqual(result["timeline"]["event_records"][0]["payload_hex"], "0203")
        self.assertEqual([g["group"] for g in result["timeline"]["cue_groups"]], [4])
        self.assertEqual([issue["detail"] for issue in result["issues"]],
                         ["Unrecognized stage group payload size.", "No recognized ordinary stage group cues."])
        self.assertEqual(stock["issues"], [])

    def test_threads_existing_lgt_decode_and_preserves_raw_post_words(self):
        data = b"BLBN\0\0\0\0"
        words = [0x40400000, 0x3E99999A, 0x40400000, 0xFFFFFFFF]
        source = {"fogData": {"near": 150.0, "far": 600.0}, "diffusionData": {"words": words},
                  "dofData": {"farStart": 25.0, "farEnd": 500.0}}

        def decode(raw):
            self.assertEqual(raw, data)
            return {"sections": source}

        def malformed(raw):
            raise ValueError("Invalid source LGT.")

        with TemporaryDirectory() as temporary:
            light = Path(temporary) / "light_data.lgt"
            light.write_bytes(data)
            identity_only = audit_stage(lighting=light, mode="stock")
            result = audit_stage(lighting=light, mode="stock", lighting_decoder=decode)
            invalid = audit_stage(lighting=light, mode="stock", lighting_decoder=malformed)

        self.assertNotIn("source_lighting_controls", identity_only)
        self.assertEqual(result["inputs"], identity_only["inputs"])
        self.assertEqual(result["source_lighting_controls"], {
            **source, "diffusionData": {"words": words, "textureStepPixels": 3.0, "diffusionParamW": 0.30000001192092896,
                                       "diffusionParam2X": 3.0, "tintRgb8": [255, 255, 255]},
        })
        self.assertEqual(invalid["inputs"], identity_only["inputs"])
        self.assertIsNone(invalid["source_lighting_controls"])
        self.assertEqual([issue["detail"] for issue in invalid["issues"]], ["Invalid source LGT."])


if __name__ == "__main__":
    unittest.main()
