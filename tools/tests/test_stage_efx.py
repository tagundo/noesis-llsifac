"""Check the PS4 mode-6 direct scale path with synthetic emitter records."""

from pathlib import Path
from struct import pack_into
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from sifac_stage_efx import read_static_mode6_half_width


def emitter(mode, width, uniform, *, local=1.0, curve=None):
    record = bytearray(0x1880 + (0x50 if curve is not None else 0))
    pack_into("<2I", record, 0, 1, 0x01000000)
    pack_into("<I", record, 0x380, 1)
    pack_into("<I", record, 0x464, mode)
    pack_into("<I", record, 0x15D4, 1)
    pack_into("<f", record, 0x30C, local)
    pack_into("<f", record, 0x1514, width)
    pack_into("<f", record, 0x155C, uniform)
    if curve is not None:
        pack_into("<4I", record, 0x1880, 0xBEEF3333, 1, 0, curve)
        pack_into("<I", record, 0x18B0, 1)
        pack_into("<I", record, 0x18C0, 0xBEEF4444)
    return record


class StageEfxTest(unittest.TestCase):

    def test_ribbon_inherits_the_carrier_particle_size(self):
        carrier = emitter(0, 0.2, 0.2, curve=0x118)
        ribbon = emitter(6, 0.5, 1.0)

        self.assertAlmostEqual(read_static_mode6_half_width(carrier, ribbon, attachment_scale_x=1.0), 0.02)

    def test_width_includes_attachment_and_both_local_scales(self):
        carrier = emitter(0, 0.2, 0.2, local=2.0)
        ribbon = emitter(6, 0.5, 0.75, local=0.5)

        self.assertAlmostEqual(read_static_mode6_half_width(carrier, ribbon, attachment_scale_x=0.5), 0.0075)

    def test_requires_evaluated_width_for_other_curves_or_random_size(self):
        ribbon = emitter(6, 0.5, 1.0, curve=0x106)
        carrier = emitter(0, 0.2, 0.2)
        with self.assertRaisesRegex(ValueError, "evaluated particle sizes"):
            read_static_mode6_half_width(carrier, ribbon, attachment_scale_x=1.0)

        pack_into("<f", carrier, 0x1518, 0.1)
        with self.assertRaisesRegex(ValueError, "Randomized or clamped"):
            read_static_mode6_half_width(carrier, emitter(6, 0.5, 1.0), attachment_scale_x=1.0)

    def test_rejects_unsupported_inheritance_and_truncated_curve(self):
        carrier = emitter(0, 0.2, 0.2, curve=0x300)
        ribbon = emitter(6, 0.5, 1.0)
        pack_into("<I", ribbon, 0x380, 4)
        with self.assertRaisesRegex(ValueError, "inheritance"):
            read_static_mode6_half_width(carrier, ribbon, attachment_scale_x=1.0)

        with self.assertRaisesRegex(ValueError, "Invalid PS4 EFX curve"):
            read_static_mode6_half_width(carrier[:-1], ribbon, attachment_scale_x=1.0)


if __name__ == "__main__":
    unittest.main()
