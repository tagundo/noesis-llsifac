"""Node scaling stays visible: travel on Reference/Move, the bundle gate, and the MemberScale detach."""
from copy import deepcopy
from hashlib import sha256
import os
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import sifac_anim_to_bundle as ab
from sifac_anim_retarget import _stage_position_curves

PATHS = {"Move": "Reference/Move", "Hips_Position": "Reference/Move/Hips_Position"}
# rig rest from data/sifas_core_skeleton.json (Reference, Move neutral; Hips_Position (0, 0.896229, 0.0040762))
NATIVE = {
    "Reference": ("member", (0., 0., 0., 1.), (0., 0., 0.)),
    "Move": ("Reference", (0., 0., 0., 1.), (0., 0., 0.)),
    "Hips_Position": ("Move", (0., 0., 0., 1.), (0., .896229, .0040762)),
}
HIPS = "Reference/Move/Hips_Position/Hips"
TEMPLATE = {
    "m_Name": "template_clip", "m_Legacy": False, "m_Compressed": False,
    "m_SampleRate": 60.0, "m_UseHighQualityCurve": True,
    "m_ClipBindingConstant": {"genericBindings": [], "pptrCurveMapping": []},
    "m_MuscleClip": {
        "m_IndexArray": [-1] * 200, "m_ValueArrayReferencePose": [], "m_ValueArrayDelta": [],
        "m_StartTime": 0.0, "m_StopTime": 1.0,
        "m_Clip": {"data": {
            "m_StreamedClip": {"data": [], "curveCount": 0},
            "m_DenseClip": {"m_FrameCount": 0, "m_CurveCount": 0, "m_SampleRate": 60.0, "m_BeginTime": 0.0,
                            "m_SampleArray": []},
            "m_ConstantClip": {"data": []},
        }},
    },
    "m_MuscleClipSize": 0,
}
TIMES = [0., 1 / 60, 2 / 60, 3 / 60]
# a source walk: 1.2 m forward, a step sideways, a crouch
HIP_SAMPLES = [(0., .896229, .0040762), (.1, .88, .4), (.3, .7, .8), (.35, .9, 1.2)]
SPIN = [(0., 0., 0., 1.), (0., .1, 0., .99498744), (0., .2, 0., .9797959), (0., .3, 0., .95393920)]


def gate(positions, source=None, require_proof=False, checks=False):
    """Rules (or (rule, check) pairs) the bundle gate reports for these position curves.

    source: the pelvis samples the curves were written from, one per TIMES entry (as sifac_anim_retarget passes).
    """
    clip = ab.sampled_clip("ch0000_so0000", TIMES, [(HIPS, SPIN)], positions)
    tree, frames, *_ = ab.build_dense_clip(deepcopy(TEMPLATE), clip)
    grid = None if source is None else ab.source_travel_on_grid(list(zip(TIMES, source)), frames)
    found = ab.nodescale_violations(tree, "test clip", source_travel=grid, require_proof=require_proof)
    return [(v["rule"], v.get("check")) for v in found] if checks else [v["rule"] for v in found]


def walk(frames=240):
    """A longer source walk (4 s at 60 fps, up to 3.4 m from the start) for the ratio check."""
    import math

    times = [i / 60 for i in range(frames)]
    hips = [(1.7 * math.sin(5 * t / 4), .896229 + .05 * math.cos(9 * t / 4), .0040762 - 2.4 * t / 4) for t in times]
    hips[0] = (0., .896229, .0040762)
    spin = [(0., math.sin(t / 4), 0., math.cos(t / 4)) for t in times]
    return times, hips, spin


class TravelOnMoveTest(unittest.TestCase):
    def test_default_split_keeps_world_travel_and_passes_the_gate(self):
        curves = _stage_position_curves(NATIVE, PATHS.get, HIP_SAMPLES)
        (move_path, move), (hip_path, hips) = curves
        self.assertEqual((move_path, hip_path), (PATHS["Move"], PATHS["Hips_Position"]))
        for group, pelvis, actual in zip(move, hips, HIP_SAMPLES):
            self.assertEqual(group[1], 0.)
            self.assertEqual((pelvis[0], pelvis[2]), (0., .0040762))
            for a, b, c in zip(group, pelvis, actual):
                self.assertAlmostEqual(a + b, c, places=12)
        self.assertEqual(gate(curves), [])

    def test_travel_on_hips_position_is_refused(self):
        self.assertIn("R2", gate([(PATHS["Hips_Position"], HIP_SAMPLES)]))

    def test_one_suit_division_is_refused(self):
        # Hips_Position Z held at rest / 1.015 (a value baked from one suit's Move scale)
        held = [(0., y, .00407619122415781 / 1.015) for _, y, _ in HIP_SAMPLES]
        self.assertIn("R5", gate([(PATHS["Move"], [(x, 0., z) for x, _, z in HIP_SAMPLES]),
                                  (PATHS["Hips_Position"], held)]))


class SourceRootProofTest(unittest.TestCase):
    """The converter gate compares the written Move + Hips_Position with the source pelvis samples (R5a)."""

    def split(self, divide=1.0):
        times, hips, spin = walk()
        (move_path, move), (hip_path, pelvis) = _stage_position_curves(NATIVE, PATHS.get, hips)
        move = [(x / divide, y, z / divide) for x, y, z in move]
        clip = ab.sampled_clip("ch0000_so0000", times, [(HIPS, spin)], [(move_path, move), (hip_path, pelvis)])
        tree, frames, *_ = ab.build_dense_clip(deepcopy(TEMPLATE), clip)
        grid = ab.source_travel_on_grid(list(zip(times, hips)), frames)
        return ab.nodescale_violations(tree, "test clip", source_travel=grid, require_proof=True)

    def test_the_undivided_split_equals_its_source(self):
        self.assertEqual(self.split(), [])
        self.assertEqual(gate(_stage_position_curves(NATIVE, PATHS.get, HIP_SAMPLES), source=HIP_SAMPLES,
                              require_proof=True), [])

    def test_a_suit_division_on_the_move_lane_is_refused_and_named(self):
        # the R17 method moved onto Reference/Move: Hips_Position stays at the rig rest, so R2 cannot see it
        for value in (0.9629999995231628, 0.9850000143051147, 1.0149999856948853):
            with self.subTest(move=value):
                found = self.split(value)
                self.assertEqual([(v["rule"], v.get("check")) for v in found], [("R5", "R5a-ratio")], found)
                self.assertIn("suit Move", found[0]["detail"])

    def test_any_other_change_of_the_travel_is_refused(self):
        curves = _stage_position_curves(NATIVE, PATHS.get, HIP_SAMPLES)
        nudged = [(curves[0][0], [(x + 1e-4, y, z) for x, y, z in curves[0][1]]), curves[1]]
        self.assertEqual(gate(nudged, source=HIP_SAMPLES, checks=True), [("R5", "R5a-diff")])

    def test_root_travel_without_source_samples_is_refused(self):
        curves = _stage_position_curves(NATIVE, PATHS.get, HIP_SAMPLES)
        self.assertEqual(gate(curves, require_proof=True, checks=True), [("R5", "R5a-unproven")])
        clip = ab.sampled_clip("c", TIMES, [(HIPS, SPIN)], curves)
        tree, *_ = ab.build_dense_clip(deepcopy(TEMPLATE), clip)
        self.assertTrue(ab._has_root_travel(tree))
        rotation_only, *_ = ab.build_dense_clip(deepcopy(TEMPLATE), ab.sampled_clip("c", TIMES, [(HIPS, SPIN)], []))
        self.assertFalse(ab._has_root_travel(rotation_only))
        self.assertEqual(ab.nodescale_violations(rotation_only, "no root motion", require_proof=False), [])

    def test_source_root_file_round_trip(self):
        import tempfile

        with tempfile.TemporaryDirectory() as folder:
            anim = Path(folder) / "ch0000_so0000.anim"
            path = ab.source_root_path(anim)
            self.assertEqual(path.name, "ch0000_so0000.source-root.json")
            ab.write_source_root(path, "ch0000_so0000", TIMES, HIP_SAMPLES)
            keys = ab.read_source_root(path)
            self.assertEqual([t for t, _ in keys], TIMES)
            self.assertEqual([p for _, p in keys], [tuple(p) for p in HIP_SAMPLES])
            path.write_text('{"schema": "other"}')
            with self.assertRaises(ValueError):
                ab.read_source_root(path)



@unittest.skipUnless(os.environ.get("NODESCALE_BODY_TEMPLATE"), "set NODESCALE_BODY_TEMPLATE=plaintext body bundle")
class InjectGateTest(unittest.TestCase):
    """inject_curves into a real member body bundle (e.g. a plaintext SIFAS ch*_so* body clip bundle)."""

    def test_refused_clip_is_never_written_and_the_split_is(self):
        import tempfile
        import UnityPy
        import nodescale_safe

        template = Path(os.environ["NODESCALE_BODY_TEMPLATE"])
        with tempfile.TemporaryDirectory() as folder:
            refused = Path(folder) / "refused.unity3d"
            source = list(zip(TIMES, HIP_SAMPLES))
            clip = ab.sampled_clip("c", TIMES, [(HIPS, SPIN)], [(PATHS["Hips_Position"], HIP_SAMPLES)])
            with self.assertRaisesRegex(ValueError, "node-scaling gate: R2"):
                ab.inject_curves(template, clip, refused, verbose=False, source_travel=source)
            self.assertFalse(refused.exists())
            curves = _stage_position_curves(NATIVE, PATHS.get, HIP_SAMPLES)
            split = ab.sampled_clip("c", TIMES, [(HIPS, SPIN)], curves)
            with self.assertRaisesRegex(ValueError, "node-scaling gate: R5 .*cannot prove"):
                ab.inject_curves(template, split, refused, verbose=False)
            self.assertFalse(refused.exists())
            divided = ab.sampled_clip("c", TIMES, [(HIPS, SPIN)], [
                (curves[0][0], [(x / 1.015, y, z / 1.015) for x, y, z in curves[0][1]]), curves[1]])
            with self.assertRaisesRegex(ValueError, "node-scaling gate: R5"):
                ab.inject_curves(template, divided, refused, verbose=False, source_travel=source)
            self.assertFalse(refused.exists())
            written = Path(folder) / "split.unity3d"
            ab.inject_curves(template, split, written, verbose=False, source_travel=source)
            violations, _ = nodescale_safe.bundle_violations("split", written.read_bytes(),
                                                             nodescale_safe.load_data_targets(None))
            self.assertEqual(violations, [])
            clips = [o for o in UnityPy.load(str(written)).objects if o.type.name == "AnimationClip"]
            self.assertTrue(clips)


@unittest.skipUnless(os.environ.get("NODESCALE_TIMELINE"), "set NODESCALE_TIMELINE=plaintext timeline[:expected sha256]")
class MemberScaleDetachTest(unittest.TestCase):
    """e.g. the Daring R16 timeline 2e8b4eb1 -> b2ccaeed (the delivered R17 timeline, detached by r17_nodescale.py)."""

    def test_detach_is_exact_and_idempotent(self):
        import nodescale_safe
        from sifac_port_timeline import _detach_member_scale

        path, _, expected = os.environ["NODESCALE_TIMELINE"].partition(":")
        raw = Path(path).read_bytes()
        targets = nodescale_safe.load_data_targets(None)
        before, _ = nodescale_safe.bundle_violations("in", raw, targets)
        self.assertIn("R4", [v["rule"] for v in before])
        edited, receipt = _detach_member_scale(raw)
        after, _ = nodescale_safe.bundle_violations("out", edited, targets)
        self.assertEqual(after, [])
        self.assertTrue(receipt["detached"])
        if expected:
            self.assertEqual(sha256(edited).hexdigest(), expected)
        self.assertEqual(_detach_member_scale(edited), (edited, {"detached": []}))


if __name__ == "__main__":
    unittest.main()
