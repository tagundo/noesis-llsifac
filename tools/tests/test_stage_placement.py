"""The native stage root and pelvis must compose to the authored group position."""
from math import isclose
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from sifac_anim_retarget import _stage_position_curves


NATIVE = {
    "Reference": ("member", (0., 0., 0., 1.), (0., 0., 0.)),
    "Move": ("Reference", (0., 0., 0., 1.), (0., 0., 0.)),
    "Hips_Position": ("Move", (0., 0., 0., 1.), (.005, .9, .004)),
}


class StagePlacementTest(unittest.TestCase):
    def test_keeps_formation_and_crouch_across_the_audio_cut_in(self):
        for poses in (
            [(-.4, .87, .62), (-.41, .89, .59)],
            [(-.02, .46, 0.), (.0, .9, .01)],
            [(.45, .88, .64), (.48, .87, .6)],
        ):
            (move_path, move), (hip_path, hips) = _stage_position_curves(NATIVE, str, poses)
            self.assertEqual((move_path, hip_path), ("Move", "Hips_Position"))
            for group, pelvis, actual in zip(move, hips, poses):
                self.assertEqual(group[1], 0.)
                self.assertEqual((pelvis[0], pelvis[2]), (.005, .004))
                self.assertTrue(all(isclose(a + b, c, abs_tol=1e-9) for a, b, c in zip(group, pelvis, actual)))

    def test_rejects_an_unrelated_rig_offset(self):
        incompatible = {**NATIVE, "Move": ("Reference", (0., 0., 0., 1.), (0., 0., 2.))}
        with self.assertRaisesRegex(ValueError, "stock SIFAS"):
            _stage_position_curves(incompatible, str, [(0., .45, .1)])
