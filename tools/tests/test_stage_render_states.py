"""Synthetic coverage for the PS4 MAD and BML render-state readers."""

from pathlib import Path
from struct import pack, pack_into
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from sifac_stage_draw_states import read_stage_draw_states
from sifac_stage_material_states import read_stage_material_states


def mad_row(*, flags, render_mask=0, render_bits=0, group=0, blend=1,
            reference=127, comparison=6, culling=0):
    table = 0x1C
    name = table + 0x60
    payload = bytearray(name)
    payload[:8] = b"mad\x00200\x00"
    pack_into("<H", payload, 0x0A, 1)
    pack_into("<I", payload, 0x18, table)
    pack_into("<4I", payload, table + 4, name, flags, render_mask, render_bits)
    pack_into("<3B", payload, table + 0x1D, blend, reference, comparison)
    payload[table + 0x28] = group
    payload[table + 0x2A] = culling
    return payload + b"test_surface\0"


class StageRenderStateTest(unittest.TestCase):

    def test_mad_defaults_and_translucent_override(self):
        opaque = read_stage_material_states(mad_row(flags=0))["test_surface"]
        self.assertEqual((opaque.group, opaque.blend_preset, opaque.alpha_reference, opaque.alpha_comparison),
                         (0, 1, 127, 6))
        self.assertTrue(opaque.depth_write)
        self.assertFalse(opaque.alpha_to_coverage)
        self.assertIsNone(opaque.culling_override)

        blended = read_stage_material_states(mad_row(flags=3, group=2, render_mask=4, blend=0))["test_surface"]
        self.assertEqual((blended.group, blended.blend_preset), (2, 0))
        self.assertFalse(blended.depth_write)
        self.assertFalse(blended.alpha_to_coverage)

    def test_mad_coverage_and_compare_override(self):
        cutout = read_stage_material_states(mad_row(flags=0x405, render_mask=8, render_bits=14,
                                                     group=1, reference=33, comparison=4, culling=2))["test_surface"]
        self.assertEqual((cutout.group, cutout.alpha_reference, cutout.alpha_comparison), (1, 33, 4))
        self.assertTrue(cutout.depth_write)
        self.assertTrue(cutout.alpha_to_coverage)
        self.assertEqual(cutout.culling_override, 2)

    def test_mad_bad_selector(self):
        with self.assertRaisesRegex(ValueError, "culling override"):
            read_stage_material_states(mad_row(flags=0x400, culling=5))

    def test_two_bml_draws_with_shared_material_keep_distinct_culling(self):
        # Two BML meshes share a material and differ only in their render flags.
        header = bytearray(28)
        header[:8] = b"BML\x00\x10\x00\x00\x00"
        pack_into("<5H", header, 12, 2, 1, 1, 0, 2)

        def chunk(tag, body):
            return pack("<4sII", tag, len(body), 0) + body

        first = bytearray(0x60)
        second = bytearray(0x60)
        second[0x5E] = 1
        body = (chunk(b"NODE", bytes(16)) + chunk(b"MESH", first) + chunk(b"MESH", second)
                + chunk(b"MATE", bytes(16)) + chunk(b"DRAW", pack("<4I", 0, 0, 0, 0))
                + chunk(b"DRAW", pack("<4I", 0, 1, 0, 0)))
        draws = read_stage_draw_states(header + body)
        self.assertEqual([(row["materialIndex"], row["baseCulling"]) for row in draws], [(0, "Back"), (0, "Off")])


if __name__ == "__main__":
    unittest.main()
