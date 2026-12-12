"""Authored BMARC tracks against the source bind in the retarget's motion reader.

sifac_motion_source needs Blender's bpy and mathutils, so these tests are skipped elsewhere. Run them in Blender:
  blender -b --factory-startup --python-exit-code 1 --python tools/tests/test_motion_source.py
"""

from pathlib import Path
import sys
from types import SimpleNamespace
import unittest
from unittest import skipIf
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from sifac_mathutil import Mat4, Quat, Vec3

try:
    import sifac_motion_source as source
except ImportError:  # bpy / mathutils exist only inside Blender
    source = None

MOTION, REST = Path("mot_08_hanayo_0170_KSO.bmarc"), Path("mod_08_hanayo.bmarc")
RIG = (("Hips", -1, (0, 1, 0)), ("Spine", 0, (0, .1, 0)), ("Head", 1, (0, .4, 0)), ("LeftHand", 1, (.5, .3, 0)),
       ("RightHand", 1, (-.5, .3, 0)), ("LeftFoot", 0, (.1, -.9, 0)), ("RightFoot", 0, (-.1, -.9, 0)),
       ("Hanayo_model_mof_root", -1, (0, 0, 0)))


def model(names=None):
    bones = []
    for index, (name, parent, offset) in enumerate(RIG):
        if names is None or name in names:
            local = Mat4.translation(Vec3(*offset))
            bones.append(SimpleNamespace(index=index, name=name, parent_index=parent, local_matrix=local,
                                         world_matrix=local))
    return SimpleNamespace(bones=bones)


def track(name, translation=(), rotation=(), scale=()):
    return SimpleNamespace(bone_name=name, translation=list(translation), rotation=list(rotation), scale=list(scale))


BOUND = (track("Hips", translation=[(0, Vec3(0, 1, 0)), (2, Vec3(.2, .9, .1))],
               rotation=[(0, Quat(0, 0, 0, 1)), (2, Quat(0, .2588, 0, .9659))]),
         track("Head", rotation=[(0, Quat(0, 0, 0, 1)), (2, Quat(.1305, 0, 0, .9914))]),
         track("Hanayo_model_mof_root", translation=[(0, Vec3())], rotation=[(0, Quat())], scale=[(0, Vec3(1, 1, 1))]))
UNBOUND = (track("armL_04", translation=[(0, Vec3(.1, 0, 0))],
                 rotation=[(0, Quat()), (1, Quat(.3827, 0, 0, .9239)), (2, Quat())], scale=[(0, Vec3(1, 1, 1))]),
           track("sensu_mode_root", translation=[(0, Vec3())], rotation=[(0, Quat())], scale=[(0, Vec3(1, 1, 1))]))


def archives(tracks, take="mot_08_hanayo_0170_KSO", rest=None):
    clip = SimpleNamespace(name=take, fps=60., end_frame=2, tracks=list(tracks))
    motion = SimpleNamespace(model=None, animations=[clip])
    rest = SimpleNamespace(model=model() if rest is None else rest, animations=[])
    return lambda path: motion if Path(path) == MOTION else rest


@skipIf(source is None, "Blender's bpy is unavailable")
class DropUnboundTracksTest(unittest.TestCase):
    def read(self, tracks, drop, **kwargs):
        with patch.object(source, "_read_archive", side_effect=archives(tracks, **kwargs)):
            return source._read_bmarc(MOTION, REST, None, drop)

    def test_default_refuses_tracks_the_bind_lacks(self):
        with self.assertRaisesRegex(ValueError, "does not contain authored tracks: armL_04, sensu_mode_root"):
            self.read(BOUND + UNBOUND, False)

    def test_drop_skips_them_reports_them_and_leaves_every_bound_pose_unchanged(self):
        dropped = self.read(BOUND + UNBOUND, True)
        self.assertEqual(dropped.dropped, (source.DroppedTrack("armL_04", "armL_04", (1, 3, 1)),
                                           source.DroppedTrack("sensu_mode_root", "sensu_mode_root", (1, 1, 1))))
        self.assertEqual((dropped.take, dropped.active_tracks), ("mot_08_hanayo_0170_KSO", 5))
        reference = self.read(BOUND, False)
        self.assertEqual(reference.dropped, ())
        self.assertEqual(dropped.bind.keys(), reference.bind.keys())
        for frame in (0, 1, 2):
            pose, expected = dropped.pose_at(frame), reference.pose_at(frame)
            self.assertEqual(pose.keys(), {name for name, _, _ in RIG})
            for name in pose:
                self.assertEqual([list(row) for row in pose[name]], [list(row) for row in expected[name]])

    def test_drop_keeps_the_cast_and_articulation_refusals(self):
        with self.assertRaisesRegex(ValueError, "same SIFAC cast"):
            self.read(BOUND + UNBOUND, True, take="mot_02_eli_0170_KSO")
        with self.assertRaisesRegex(ValueError, "incomplete performer bind"):
            self.read(BOUND[:2] + UNBOUND, True, rest=model({"Hips", "Spine", "Head", "LeftHand", "RightHand",
                                                              "LeftFoot"}))

    def test_drop_refuses_a_repeated_dropped_bone_and_a_take_with_nothing_bound(self):
        with self.assertRaisesRegex(ValueError, "repeats bone sensu_mode_root"):
            self.read(BOUND + UNBOUND + UNBOUND[1:], True)
        with self.assertRaisesRegex(ValueError, "No authored track of the take binds"):
            self.read(UNBOUND, True)

    def test_fbx_input_does_not_take_the_option(self):
        with self.assertRaisesRegex(ValueError, "applies to BMARC input"):
            source.read_motion("mot_08_hanayo_0170_KSO.fbx", drop_unbound_tracks=True)


if __name__ == "__main__":
    result = unittest.main(argv=[sys.argv[0]], exit=False).result
    if not result.wasSuccessful():
        raise SystemExit(1)
