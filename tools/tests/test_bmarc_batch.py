"""Strict batch pairing and dispatch tests without Blender or game assets."""

from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import sifac_anim_retarget as retarget
import sifac_bmarc_batch as batch
from sifac_scene import canonical_bone_name


def parse_fixture(raw, stem):
    if stem.casefold().startswith("mod_"):
        names = ["Hips", "Spine", "Head", "LeftHand", "RightHand", "LeftFoot", "RightFoot"]
        if stem == "mod_04_umi":
            names.append("Umi_model_mof_root")
            if raw == b"duplicate bind":
                names.append("Umi_mode_mof_root")
        return SimpleNamespace(model=SimpleNamespace(bones=[SimpleNamespace(name=name) for name in names]))
    names = ["LeftHand"]
    if stem.startswith("mot_04_umi_0340_"):
        if raw == b"unknown track":
            names.append("Umi_mode_mof_roo")
        else:
            names.append("Umi_mode_mof_root")
            if raw == b"duplicate track":
                names.append("Umi_model_mof_root")
    tracks = [SimpleNamespace(bone_name=name, translation=[], rotation=[(0, 0)], scale=[]) for name in names]
    if raw == b"wrong actor":
        stem = "mot_09_nico_0550_MTH"
    clip = SimpleNamespace(name=stem, fps=60., end_frame=120, tracks=tracks)
    return SimpleNamespace(model=None, animations=[clip])


class BatchTests(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name).resolve()
        self.motion = self.root / "motions"
        self.models = self.root / "models"
        self.output = self.root / "output"
        self.motion.mkdir()
        self.models.mkdir()
        parser = patch.object(batch, "parse_bmarc", side_effect=parse_fixture)
        parser.start()
        self.addCleanup(parser.stop)

    def file(self, path, contents=b"fixture"):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(contents)
        return path

    def run_cli(self, *extra, strict=True):
        args = ["--batch", str(self.motion), "--outdir", str(self.output)]
        if strict:
            args += ["--models-dir", str(self.models)]
        with patch.object(retarget, "_argv", return_value=args + list(extra)), redirect_stdout(StringIO()) as out:
            with redirect_stderr(StringIO()) as err:
                status = retarget.main()
        return status, out.getvalue(), err.getvalue()

    def test_each_song_uses_its_audio_aligned_source_range(self):
        self.file(self.models / "mod_01_honoka.bmarc")
        self.file(self.motion / "mot_01_honoka_0550_SML.bmarc")
        self.file(self.motion / "mot_01_honoka_0551_SML.bmarc")
        clocks = self.file(self.root / "clocks.json", b'{"0550":{"start":25,"end":100}}')
        status, output, _ = self.run_cli("--song-clocks", str(clocks), "--plan-only")
        self.assertEqual(status, 1)
        first, second = json.loads(output)["jobs"]
        self.assertEqual((first["song_id"], first["source_start"], first["source_end"]), ("0550", 25, 100))
        self.assertEqual(second["status"], "needs_review")
        with patch.object(retarget, "retarget_file") as called:
            status, _, _ = self.run_cli("--song-clocks", str(clocks))
        self.assertEqual(status, 1)
        called.assert_called_once()
        self.assertEqual((called.call_args.kwargs["frame_start"], called.call_args.kwargs["frame_end"]), (25, 100))

    def test_sample_count_clock_uses_the_authored_rate_and_covers_fractional_end(self):
        self.file(self.models / "mod_01_honoka.bmarc")
        self.file(self.motion / "mot_01_honoka_0550_SML.bmarc")
        self.file(self.motion / "mot_01_honoka_0551_SML.bmarc")
        clocks = self.file(self.root / "clocks.json", json.dumps({
            "0550": {"start": 30, "audio_samples": 24_001, "audio_rate": 48_000},
            "0551": {"start": 90, "audio_samples": 24_001, "audio_rate": 48_000},
        }).encode())
        status, output, _ = self.run_cli("--song-clocks", str(clocks), "--plan-only")
        self.assertEqual(status, 1)
        first, second = json.loads(output)["jobs"]
        self.assertEqual((first["source_start"], first["source_end"]), (30, 61))
        self.assertEqual(first["audio_duration"], 24_001 / 48_000)
        self.assertIn("does not cover", second["reason"])
        self.assertFalse(self.output.exists())
        with patch.object(retarget, "retarget_file") as called:
            status, _, _ = self.run_cli("--song-clocks", str(clocks))
        self.assertEqual(status, 1)
        called.assert_called_once()
        self.assertEqual((called.call_args.kwargs["frame_start"], called.call_args.kwargs["frame_end"]), (30, 61))

    def test_legacy_and_sample_count_clock_are_not_combined(self):
        clocks = self.file(self.root / "clocks.json", b'{"0550":{"start":25,"end":100,"audio_rate":48000}}')
        with self.assertRaisesRegex(ValueError, "inclusive raw end frame or exact audio sample count"):
            batch._song_clocks(clocks)

    def test_real_measured_clock_boundaries(self):
        self.assertEqual(batch.audio_source_end(749, 5_313_601, 48_000, 60), 7392)
        self.assertEqual(batch.audio_source_end(600, 5_540_153, 48_000, 60), 7526)
        self.assertEqual(batch.audio_source_end(100, 24_000, 48_000, 60), 130)
        self.assertEqual(batch.audio_source_end(100, 24_001, 48_000, 30), 116)

    def test_bind_validation_rejects_wrong_performer_and_missing_active_tracks(self):
        bones = {"Hips", "Spine", "Head", "LeftHand", "RightHand", "LeftFoot", "RightFoot"}
        with self.assertRaisesRegex(ValueError, "same SIFAC cast"):
            batch.check_motion_binding(bones, {"Head"}, take_name="mot_01_honoka_0550_SML",
                                       model_name="mod_09_nico")
        with self.assertRaisesRegex(ValueError, "does not contain authored tracks: LeftHandIndex1"):
            batch.check_motion_binding(bones, {"Head", "LeftHandIndex1"}, take_name="mot_01_honoka_0550_SML",
                                       model_name="mod_01_honoka")

    def test_authored_umi_typo_binds_and_keeps_unknown_and_duplicate_tracks_strict(self):
        model = self.file(self.models / "mod_04_umi.bmarc")
        motion = self.file(self.motion / "mot_04_umi_0340_SST.bmarc")
        status, output, _ = self.run_cli("--plan-only")
        self.assertEqual(status, 0)
        self.assertEqual(json.loads(output)["jobs"][0]["bound_tracks"], 2)

        for contents, reason in ((b"unknown track", "does not contain authored tracks: Umi_mode_mof_roo"),
                                 (b"duplicate track", "repeats a bone name")):
            with self.subTest(contents=contents):
                motion.write_bytes(contents)
                status, output, _ = self.run_cli("--plan-only")
                self.assertEqual(status, 1)
                self.assertIn(reason, json.loads(output)["jobs"][0]["reason"])

        motion.write_bytes(b"fixture")
        model.write_bytes(b"duplicate bind")
        status, output, _ = self.run_cli("--plan-only")
        self.assertEqual(status, 1)
        self.assertIn("duplicate bone names", json.loads(output)["jobs"][0]["reason"])

    def test_drop_unbound_returns_the_unbound_tracks_and_keeps_the_cast_and_bind_refusals(self):
        bones = {"Hips", "Spine", "Head", "LeftHand", "RightHand", "LeftFoot", "RightFoot"}
        tracks = {"Head", "sensu_mode_root", "armL_04"}
        take = "mot_08_hanayo_0170_KSO"
        with self.assertRaisesRegex(ValueError, "does not contain authored tracks: armL_04, sensu_mode_root"):
            batch.check_motion_binding(bones, tracks, take_name=take, model_name="mod_08_hanayo")
        self.assertEqual(batch.check_motion_binding(bones, tracks, take_name=take, model_name="mod_08_hanayo",
                                                    drop_unbound=True), ["armL_04", "sensu_mode_root"])
        self.assertEqual(batch.check_motion_binding(bones, {"Head"}, take_name=take, model_name="mod_08_hanayo",
                                                    drop_unbound=True), [])
        with self.assertRaisesRegex(ValueError, "same SIFAC cast"):
            batch.check_motion_binding(bones, tracks, take_name=take, model_name="mod_02_eli", drop_unbound=True)
        with self.assertRaisesRegex(ValueError, "incomplete performer bind"):
            batch.check_motion_binding(bones - {"RightFoot"}, tracks, take_name=take, model_name="mod_08_hanayo",
                                       drop_unbound=True)

    def test_drop_unbound_tracks_option_takes_one_motion_and_names_its_report(self):
        rest = self.file(self.models / "mod_08_hanayo.bmarc")
        motion = self.file(self.motion / "mot_08_hanayo_0170_KSO.bmarc")
        report = self.root / "dropped.json"
        single = ["--sifac", str(motion), "--source-rest", str(rest), "--out", str(self.root / "body.anim")]
        for extra, expected in (([], None), (["--drop-unbound-tracks", str(report)], str(report))):
            with self.subTest(extra=extra), patch.object(retarget, "retarget_file") as called, \
                    patch.object(retarget, "_argv", return_value=single + extra):
                self.assertEqual(retarget.main(), 0)
                self.assertEqual(called.call_args.kwargs["dropped_tracks_report"], expected)
        batch_args = ["--batch", str(self.motion), "--outdir", str(self.output), "--drop-unbound-tracks", str(report)]
        with patch.object(retarget, "retarget_file") as called, patch.object(retarget, "_argv", return_value=batch_args), \
                redirect_stderr(StringIO()) as err, self.assertRaises(SystemExit):
            retarget.main()
        called.assert_not_called()
        self.assertIn("takes one motion", err.getvalue())

    def test_dropped_track_report_lists_each_skipped_track_with_its_key_counts(self):
        source = SimpleNamespace(take="mot_08_hanayo_0170_KSO", active_tracks=83, dropped=(
            SimpleNamespace(bone="armL_04", track="armL_04", keys=(26, 1889, 2)),
            SimpleNamespace(bone="sensu_mode_root", track="sensu_mode_root", keys=(1, 1, 1))))
        document = retarget.dropped_tracks_document(source, self.motion / "mot_08_hanayo_0170_kso.bmarc",
                                                    str(self.models / "mod_08_hanayo.bmarc"))
        self.assertEqual(document, {
            "schema": "sifac-dropped-tracks/1", "motion": "mot_08_hanayo_0170_kso.bmarc",
            "sourceRest": "mod_08_hanayo.bmarc", "take": "mot_08_hanayo_0170_KSO", "activeTracks": 83,
            "boundTracks": 81, "dropped": [
                {"bone": "armL_04", "track": "armL_04", "keys": {"translation": 26, "rotation": 1889, "scale": 2}},
                {"bone": "sensu_mode_root", "track": "sensu_mode_root",
                 "keys": {"translation": 1, "rotation": 1, "scale": 1}}]})
        self.assertEqual(retarget.dropped_tracks_document(SimpleNamespace(take="t", active_tracks=5, dropped=()),
                                                          "mot_01_honoka_0150_X.bmarc", None)["dropped"], [])

    def test_authored_eli_spelling_binds_to_the_original_bone(self):
        bones = batch._rig_names(["Hips", "Spine", "Head", "LeftHand", "RightHand", "LeftFoot", "RightFoot",
                                  "Eli_model_mof_root", "Rin_mode_mof_root"])
        tracks = {canonical_bone_name(name) for name in ("Head", "Eli_mode_mof_root")}
        self.assertEqual(tracks, {"Head", "Eli_model_mof_root"})
        batch.check_motion_binding(bones, tracks, take_name="mot_02_eli_0170_KSO", model_name="mod_02_eli")
        # Rin's model and takes agree on the 'mode' spelling, so it stays as authored.
        self.assertEqual(canonical_bone_name("Rin_mode_mof_root"), "Rin_mode_mof_root")
        # A rig holding both spellings would bind two names to one bone, so it stays refused.
        with self.assertRaisesRegex(ValueError, "duplicate bone names"):
            batch._rig_names(["Eli_model_mof_root", "Eli_mode_mof_root"])

    def test_plan_uses_cast_profiles_and_deduplicates_identical_originals(self):
        honoka = self.file(self.models / "a" / "mod_01_honoka.bmarc")
        self.file(self.models / "b" / "mod_01_honoka.bmarc")
        self.file(self.models / "mod_01_other_0550.bmarc")
        nico = self.file(self.models / "mod_09_nico.bmarc")
        for name in ("mot_01_honoka_0550_SML.bmarc", "mot_09_nico_0540_MTH.bmarc"):
            self.file(self.motion / name)
        self.file(self.motion / "st001.bmarc")
        template = self.file(self.root / "profile" / "honoka.unity3d")
        profile = self.file(self.root / "profile" / "targets.json", json.dumps({
            "01_honoka": {"bundle_template": "honoka.unity3d", "bundle_target": "HonokaStock"}
        }).encode())
        status, output, _ = self.run_cli("--profiles", str(profile), "--plan-only")
        self.assertEqual(status, 0)
        jobs = json.loads(output)["jobs"]
        self.assertEqual([job["options"]["source_rest"] for job in jobs], [str(honoka), str(nico)])
        self.assertEqual(jobs[0]["options"]["bundle_template"], str(template))
        self.assertEqual(jobs[0]["options"]["bundle_target"], "HonokaStock")
        self.assertEqual(jobs[0]["formats"], ["anim", "unity"])
        self.assertEqual(jobs[1]["formats"], ["anim"])
        self.assertFalse(self.output.exists())

    def test_ambiguous_models_need_explicit_override_and_name_overlap_is_ignored(self):
        first = self.file(self.models / "a" / "mod_01_honoka.bmarc", b"first")
        self.file(self.models / "b" / "mod_01_honoka.bmarc", b"second")
        self.file(self.models / "stg_0540.bmarc")
        self.file(self.models / "mod_09_other_0540.bmarc")
        self.file(self.motion / "mot_01_honoka_0550_SML.bmarc")
        self.file(self.motion / "mot_09_nico_0540_MTH.bmarc")
        status, output, _ = self.run_cli("--plan-only")
        self.assertEqual(status, 1)
        honoka, nico = json.loads(output)["jobs"]
        self.assertIn("Ambiguous", honoka["reason"])
        self.assertIn("No original mod_09_nico.bmarc", nico["reason"])
        profile = self.file(self.root / "targets.json", json.dumps({"01_honoka": {
            "source_rest": str(first.relative_to(self.root)),
        }}).encode())
        status, output, _ = self.run_cli("--profiles", str(profile), "--plan-only")
        honoka, nico = json.loads(output)["jobs"]
        self.assertEqual(honoka["options"]["source_rest"], str(first))
        self.assertEqual(honoka["status"], "ready")
        self.assertEqual(nico["status"], "needs_review")
        self.assertEqual(status, 1)

    def test_case_insensitive_collisions_and_wrong_authored_cast_do_not_dispatch(self):
        nico = self.file(self.models / "mod_09_nico.bmarc")
        self.file(self.models / "mod_01_honoka.bmarc")
        # Parent names differ by case. This can be created on the test host
        # even when the intended destination is on a different filesystem.
        self.file(self.motion / "A" / "mot_01_honoka_0550_SML.bmarc")
        self.file(self.motion / "a" / "mot_01_honoka_0550_SML.bmarc")
        if len(list(self.motion.iterdir())) == 1:
            self.skipTest("Case-only source paths cannot coexist on this host.")
        self.file(self.motion / "mot_01_honoka_0551_SML.bmarc", b"wrong actor")
        nico_motion = self.file(self.motion / "mot_09_nico_0540_MTH.bmarc")
        with patch.object(retarget, "retarget_file") as called:
            status, _, errors = self.run_cli()
        self.assertEqual(status, 1)
        self.assertEqual(errors.count("collides"), 2)
        self.assertIn("same SIFAC cast", errors)
        called.assert_called_once()
        self.assertEqual(called.call_args.args[0], nico_motion)
        self.assertEqual(called.call_args.kwargs["source_rest"], str(nico))
        self.assertEqual(called.call_args.kwargs["take"], nico_motion.stem)

    def test_existing_same_rest_batch_keeps_manual_model_argument(self):
        rest = self.file(self.models / "mod_01_honoka.bmarc")
        motion = self.file(self.motion / "mot_01_honoka_0550_SML.bmarc")
        with patch.object(retarget, "retarget_file") as called:
            status, _, _ = self.run_cli("--source-rest", str(rest), "--source-world-shoulders", strict=False)
        self.assertEqual(status, 0)
        called.assert_called_once()
        self.assertEqual(called.call_args.args[0], motion)
        self.assertEqual(called.call_args.kwargs["source_rest"], rest)
        self.assertFalse(called.call_args.kwargs["preserve_shoulder_bind"])


if __name__ == "__main__":
    unittest.main()
