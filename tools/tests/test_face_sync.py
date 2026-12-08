"""Source coverage and native track selection without game assets."""

from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from types import ModuleType
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import sifac_face_sync as sync


class FaceSyncTests(unittest.TestCase):
    def setUp(self):
        self.eyes = Mock()
        self.face = Mock()
        self.timeline = Mock()
        core = ModuleType("webtools.core")
        core.sifac_native_eye_binding = self.eyes
        core.sifac_native_face = self.face
        core.mv_studio_timeline = self.timeline
        package = ModuleType("webtools")
        package.core = core
        modules = patch.dict(sys.modules, {"webtools": package, "webtools.core": core})
        modules.start()
        self.addCleanup(modules.stop)

    def test_reports_unmapped_components_even_when_the_same_preset_has_bound_eyes(self):
        commands = [
            {"opcode": 10, "index": 0, "sourceFrame": 60, "sourceDuration": 8,
             "values": {"presetId": 2}},
            {"opcode": 17, "index": 1, "sourceFrame": 70, "sourceDuration": 5,
             "values": {"tearyStrength": .4}},
            {"opcode": 22, "index": 2, "sourceFrame": 80, "sourceDuration": 4,
             "values": {"eyeControlValue": 25}},
            {"opcode": 21, "index": 3, "sourceFrame": 100, "sourceDuration": 15, "values": {}},
            {"opcode": 21, "index": 4, "sourceFrame": 700, "sourceDuration": 10, "values": {}},
        ]
        self.face.read_presets.return_value = {2: [{"facialId": 100, "weight": 1},
                                                   {"facialId": 241, "weight": .5}]}
        self.eyes.blink_cues.return_value = ([{"start": 2.5}], {"boundBlinkCommands": 1})
        self.eyes.gaze_cues.return_value = ([{"sourceEvent": 3}], {"boundCommands": 1})
        with patch.object(sync, "read_performer_timeline", return_value={"events": commands}) as read:
            plan = sync.make_plan(b"source timeline", b"source preset", performer_id=7, audio_lead=1500,
                                  duration=6, eye_bindings={100: (1, b"ANI")}, face_bank="stock-test-head")
        read.assert_called_once_with(b"source timeline", performer_id=7)
        self.eyes.blink_cues.assert_called_once()
        self.eyes.held_eyelid_cues.assert_not_called()
        self.assertEqual(plan["coverage"]["unmappedCommands"], {"preset": 1, "tears": 1, "eyeStrength": 1})
        first, *_, last = plan["unmapped"]
        self.assertEqual(first["components"], [{"facialId": 241, "weight": .5}])
        self.assertEqual(last["reason"], "outsidePlayback")
        self.assertEqual(plan["coverage"]["outsidePlayback"], 1)

    def test_native_gaze_only_keeps_eye_and_lip_tracks(self):
        eye, mouth = {"id": "eye", "kind": "eyes", "muted": True}, {"id": "mouth", "kind": "mouth"}
        gaze = {"id": "gaze", "kind": "gaze", "muted": True, "binding": "/EntryPoint/Live/Members/Member2"}
        other_gaze = {**gaze, "id": "other", "binding": "/EntryPoint/Live/Members/Member3"}
        self.timeline.parse_timeline.return_value = {"tracks": [eye, gaze, mouth, other_gaze]}
        self.timeline.export_timeline.return_value = b"native output"
        active_gaze = {**gaze, "muted": False}
        new_gaze = {**active_gaze, "events": ["source gaze"]}
        self.eyes._bind.return_value = new_gaze
        plan = {"schema": sync.PLAN_SCHEMA, "blinks": [], "heldEyelids": [], "gaze": ["source gaze"]}
        output, receipt = sync.apply_plan(b"native input", "mv", plan, member_slot=2)
        self.assertEqual((output, receipt["memberSlot"]), (b"native output", 2))
        self.eyes._bind.assert_called_once_with([eye, active_gaze, mouth, other_gaze], "gaze", ["source gaze"], 2)
        self.timeline.export_timeline.assert_called_once_with(b"native input", "mv", [eye, new_gaze, mouth, other_gaze])
        self.assertTrue(gaze["muted"])
        self.eyes.add_held_eyelids.assert_not_called()

    def test_held_only_clears_selected_donor_eye_lane_before_binding(self):
        eye, gaze = ({"id": key} for key in ("eye", "gaze"))
        self.timeline.parse_timeline.return_value = {"tracks": [eye, gaze]}
        self.timeline.export_timeline.return_value = b"cleared eye slot"
        self.eyes._bind.return_value = {"id": "eye", "events": []}
        self.eyes.add_held_eyelids.return_value = b"native output"
        plan = {"schema": sync.PLAN_SCHEMA, "blinks": [], "heldEyelids": ["source wink"], "gaze": []}
        self.assertEqual(sync.apply_plan(b"native input", "mv", plan, member_slot=1)[0], b"native output")
        self.eyes._bind.assert_called_once_with([eye, gaze], "eyes", [], 1)
        self.eyes.add_held_eyelids.assert_called_once_with(b"cleared eye slot", "mv", cues=["source wink"], member_slot=1)

    def test_explicit_mapping_matches_only_selected_performer_and_detects_duplicates(self):
        with TemporaryDirectory() as temp:
            root = Path(temp)
            other = root / "mot_09_nico_facial_104_Rsmilewink.bma"
            selected = root / "mot_01_honoka_facial_104_Rsmilewink.bma"
            other.write_bytes(b"nico")
            selected.write_bytes(b"honoka")
            self.assertEqual(sync.load_eye_bindings(root, 1, {104: 12}), {104: (12, b"honoka")})
            with self.assertRaisesRegex(ValueError, "Missing facial motions"):
                sync.load_eye_bindings(root, 1, {105: 13})
            (root / "mot_01_honoka_facial_104_other.bma").write_bytes(b"duplicate")
            with self.assertRaisesRegex(ValueError, "Several original facial motions"):
                sync.load_eye_bindings(root, 1, {104: 12})
        with self.assertRaisesRegex(ValueError, "verified closed-eye index 1"):
            sync.load_eye_bindings(None, 1, {100: 12})
        with self.assertRaisesRegex(ValueError, "verified eye pose pairs"):
            sync.load_eye_bindings(None, 1, {120: 5})
        with self.assertRaisesRegex(ValueError, "Identify the destination face bank"):
            sync.make_plan(b"source timeline", b"source preset", performer_id=1, audio_lead=1000, duration=5,
                           eye_bindings={104: (12, b"ANI")})

    def test_saved_plan_rejects_clock_mismatch_and_unreproducible_cues(self):
        source = b"selected character timeline"
        presets = b"selected face preset"
        self.eyes.gaze_cues.return_value = ([{"sourceEvent": 1, "start": 2., "stop": 2.5, "target": 31}],
                                           {"boundCommands": 1})
        self.face.read_presets.return_value = {}
        with (patch.object(sync, "read_performer_timeline", return_value={"events": []}),
              patch.object(sync, "load_presets", return_value=presets)):
            options = {"performer_id": 7, "audio_lead": 1000, "duration": 5.}
            plan = sync.make_plan(source, presets, **options)
            sync.verify_inputs(plan, source, Path("presets.bin"), **options)
            with self.assertRaisesRegex(ValueError, "soundtrack clock"):
                sync.verify_inputs(plan, source, Path("presets.bin"), **{**options, "audio_lead": 950})
            edited = {**plan, "gaze": [{**plan["gaze"][0], "target": 34}]}
            with self.assertRaisesRegex(ValueError, "differs from the verified cues"):
                sync.verify_inputs(edited, source, Path("presets.bin"), **options)

    def test_native_gaze_strength_expires_at_the_source_boundary(self):
        command = {"opcode": 22, "index": 7, "sourceFrame": 60, "sourceDuration": 30,
                   "values": {"eyeFacialId": 100, "eyeControlValue": 60}}
        cue = {"sourceEvent": 3, "start": 0.5, "stop": 3.5, "target": 33, "weightForDirection": 0.5}
        clips, bound, unsupported = sync._gaze_strength_intervals(
            {"events": [command]}, [cue], audio_lead=500, duration=4)
        self.assertEqual([(row["start"], row["stop"], row["weightForDirection"]) for row in clips],
                         [(0.5, 1.5, 0.5), (1.5, 2.0, 0.30), (2.0, 3.5, 0.5)])
        self.assertEqual((bound, unsupported), ({7}, []))
        self.assertEqual(clips[1]["sourceStrengthEvent"], 7)

    def test_overlapping_strength_events_are_explicitly_unmapped(self):
        command = {"opcode": 22, "index": 7, "sourceFrame": 60, "sourceDuration": 30,
                   "values": {"eyeFacialId": 100, "eyeControlValue": 60}}
        commands = [command, {**command, "index": 8, "sourceFrame": 80}]
        cue = {"sourceEvent": 3, "start": 0.5, "stop": 3.5, "target": 33}
        actual = sync._gaze_strength_intervals({"events": commands}, [cue], audio_lead=500, duration=4)
        self.assertEqual(actual, ([cue], set(), [7, 8]))


if __name__ == "__main__":
    unittest.main()
