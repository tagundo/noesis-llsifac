"""Check stage source provenance without any game installation."""

from hashlib import sha256
from pathlib import Path
from struct import pack_into
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from btl_parse import CELL, DESCRIPTOR, EVENT, HEADER
from sifac_port_timeline import _stage
from sifac_stage_audit import SCHEMA, audit_stage
from test_native import build_arc, make_cmp


def stage_timeline(group_payload=b"\x02\0\0\0", share_ordinary_event=False):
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
    secondary_cells = 4 if share_ordinary_event else 2
    descriptors = DESCRIPTOR.pack(3, 1, 4, 0) + DESCRIPTOR.pack(3, 2, secondary_cells, 4 * CELL.size)
    cell_offsets = offsets + offsets[:1] if share_ordinary_event else offsets
    cells = b"".join(CELL.pack(edge, offset) for offset in cell_offsets for edge in (1, 0))
    table = descriptors + cells + b"".join(rows)
    header = HEADER.pack(b"BTL\0", 2, len(cell_offsets) * 2, 3, 1, HEADER.size + len(table) - 20)
    return header + table + source


def _effect(texture_index=0):
    emitter, table = 0x1D0, 0x1D0 + 0x1880
    raw = bytearray(table + 0x50 + 0x230)
    pack_into("<I4xI", raw, 0, 0x05080201, len(raw))
    pack_into("<I", raw, 0xBC, 1)
    pack_into("<I", raw, 0xE4, 60)
    raw[emitter] = 1
    name = "エミッタ".encode("cp932")
    raw[emitter + 0x28:emitter + 0x28 + len(name)] = name
    pack_into("<iI", raw, emitter + 0x598 + 4, texture_index, 1)
    pack_into("<4I", raw, emitter + 0x598 + 0x14, 4, 4, 2, 24)
    pack_into("<I", raw, table, 1)
    pack_into("<I", raw, table + 0x50, 0xBEEF5555)
    raw[table + 0x54:table + 0x58] = b"Star"
    return bytes(raw)


def _texture(sample):
    raw = bytearray(64)
    raw[:4] = b"btx\0"
    pack_into("<HH", raw, 8, 256, 128)
    pack_into("<I", raw, 0x18, 48)
    pack_into("<I", raw, 0x24, 40)
    raw[40:44] = b"star"
    raw[48] = sample
    return bytes(raw)


def _gimmicks():
    raw = bytearray(0x110)
    raw[:4] = b"BLBN"
    raw[16:24] = b"SYM\0\x18\0\0\0"
    pack_into("<QQ4xI", raw, 28, 0x80, 0x40, 0x70)
    raw[0x40:0x50] = b"s_gimmick_datas\0"
    pack_into("<I", raw, 0x80 + 0x58, 31)
    return bytes(raw)


def _material():
    raw = bytearray(0x150)
    raw[:8] = b"mad\x00200\0"
    pack_into("<H", raw, 10, 1)
    pack_into("<I", raw, 24, 0x40)
    pack_into("<HH", raw, 40, 1, 1)
    pack_into("<II", raw, 48, 0xA0, 0xD0)
    pack_into("<I", raw, 0x44, 0x100)
    pack_into("<HB", raw, 0x64, 0, 1)
    pack_into("<4I", raw, 0xA0, 0x123, 0x120, 0, 0x130)
    pack_into("<I", raw, 0xD4, 0x110)
    raw[0xD0 + 22] = 1
    for offset, name in ((0x100, b"Material"), (0x110, b"ll3model-stage"), (0x120, b"star"), (0x130, b"DiffuseMap")):
        raw[offset:offset + len(name)] = name
    return bytes(raw)


def _animated_stage_members():
    model = bytearray(0x60)
    model[:4] = b"BML\0"
    pack_into("<4sIIQQ", model, 28, b"NODE", 16, 0, 72, 85)
    model[72:84] = b"monitor_root"
    model[85:90] = b"stage"
    animation = bytearray(24)
    animation[:4] = b"ANHD"
    pack_into("<ff", animation, 16, 30, 480)
    return [("mdl", "static.bmarc", b"BMAR104\0" + build_arc([("BML", "view", model)])),
            ("anm", "screen_move.bmarc", b"BMAR104\0" + build_arc([("BMA", "animation", animation)]))]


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

    def test_native_plan_resolves_original_groups_effect_ids_and_btx_members(self):
        gmk, effect, texture = _gimmicks(), _effect(), _texture(0x80)
        control_bundle = build_arc([("", "gimmick_data.gmk", gmk), ("", "light_data.lgt", b"BLBN")])
        archive = build_arc([("acc", "data", make_cmp(control_bundle)), ("efx", "ef_031_example", effect),
                             ("", "material.mad", _material()),
                             ("tex", "label", texture), ("SARC", "native", build_arc([("bin", "shader", b"GCN")])),
                             *_animated_stage_members()])

        def gimmick_decoder(raw):
            self.assertEqual(raw, gmk)
            return [{"kind": 6, "name": "screen", "unknownIds": [-1, 2, -1],
                     "attachment": "monitor_root", "clip": "screen_move"}]

        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "stage.pac").write_bytes(archive)
            (root / "timeline.btlb").write_bytes(stage_timeline(share_ordinary_event=True))
            (root / "alternative.btx").write_bytes(_texture(0x90))
            (root / "ef_032_unknown.efx").write_bytes(b"unsupported particle")
            (root / "ef_033_dangling.efx").write_bytes(_effect(1))
            decoders = {"gimmick_decoder": gimmick_decoder,
                        "lighting_decoder": lambda data: {"sections": {"fogData": {"near": 30}}}}
            spec = {"timeline": "timeline.btlb", "archives": ["stage.pac"]}
            with patch("sifac_stage_audit.modtools_stage_decoders", return_value=decoders):
                report = _stage(spec, root)
                problematic = _stage({**spec, "assets": ["alternative.btx", "ef_032_unknown.efx",
                                                         "ef_033_dangling.efx"]}, root)

        self.assertEqual(report["issues"], [])
        self.assertFalse(report["nativeVerified"])
        self.assertEqual(report["inputs"]["lighting"]["memberPath"], ["data.pac", "light_data.lgt"])
        self.assertEqual(report["source_post_profile"]["sections"], {"fogData": {"near": 30}})
        links = report["source_gimmick_links"]
        self.assertEqual(links["ordinaryCueLinks"][0]["descriptorOrdinals"], [0])
        descriptor, = links["descriptors"]
        self.assertEqual(descriptor["effectRegistryId"], 31)
        self.assertEqual(descriptor["effectAsset"]["status"], "resolved")
        contract = report["source_scene_requirements"]
        self.assertEqual(contract["nativePlaybackEvidence"], "unverified")
        self.assertEqual(contract["scene"]["post"],
                         [{"sourceSection": "fogData", "requiredCapabilities": ["stage_material_fog"]}])
        self.assertEqual(contract["scene"]["controls"]["gimmicks"]["sha256"], sha256(gmk).hexdigest())
        attached, = contract["scene"]["attachments"]
        self.assertEqual(attached["take"]["status"], "resolved")
        take, = attached["take"]["candidates"]
        self.assertEqual((take["take"], take["fps"], take["endFrame"]), ("screen_move", 30, 480))
        self.assertEqual(attached["attachment"]["status"], "resolved")
        self.assertEqual(attached["attachment"]["candidates"][0]["parent"], "stage")
        self.assertEqual(contract["scenario"]["ordinaryCueLinks"], links["ordinaryCueLinks"])
        self.assertEqual(contract["scenario"]["tracks"][0]["commands"], [
            {"opcode": 50, "sourceBinding": "unmapped", "count": 1},
            {"opcode": 299, "sourceBinding": "resolved", "count": 1},
        ])
        self.assertEqual(contract["scenario"]["tracks"][1]["commands"], [
            {"opcode": 299, "sourceBinding": "unmapped", "count": 2},
        ])
        particle, = report["source_assets"]["effects"]
        self.assertEqual(particle["emitters"][0]["name"], "エミッタ")
        self.assertEqual(particle["emitters"][0]["textureSlots"][0]["resource"], "Star")
        self.assertEqual(particle["textures"][0]["asset"]["candidates"][0]["sha256"], sha256(texture).hexdigest())
        materials, = report["source_assets"]["materials"]
        self.assertEqual(materials["materialBindings"], [{"material": "Material", "shaderIndices": [0]}])
        shader, = materials["shaders"]
        self.assertEqual(shader["name"], "ll3model-stage")
        self.assertEqual(shader["textures"][0]["asset"]["status"], "resolved")
        self.assertEqual([row["memberPath"] for row in report["source_assets"]["shaderFiles"]],
                         [["native.sarc"], ["native.sarc", "shader.bin"]])
        self.assertEqual(problematic["source_assets"]["effects"][0]["textures"][0]["asset"]["status"], "ambiguous")
        self.assertEqual(problematic["source_assets"]["effects"][1]["registryId"], 32)
        self.assertEqual([issue["detail"] for issue in problematic["issues"]],
                         ["Unsupported source EFX header.", "Dangling EFX texture index."])


if __name__ == "__main__":
    unittest.main()
