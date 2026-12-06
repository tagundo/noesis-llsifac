"""Synthetic tests for evidence gates and native lip weight dispatch."""

from hashlib import sha256
import json
from pathlib import Path
import random
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import sifac_lip_calibration as calibration
from sifac_lip_pairs import _Source, _Stock, _WeakCueClock, _clock, _extended_clock, _mark_stable_weights, _match, _member_coverage
from sifac_lip_repeats import _stock_candidates, apply_repeat_joins
from sifac_lip_sync import _reference_repeat_joins, _reference_weights, _source_repeat_joins


def song(song_id, *rows):
    return {"song_id": song_id, "pairs": [
        {"shape": shape, "duration_frames": duration, "weight": weight}
        for shape, duration, weight, count in rows for _ in range(count)
    ]}


class LipCalibrationTests(unittest.TestCase):
    def test_uses_independently_supported_shape_only(self):
        profile = calibration.fit_profile([
            song("0000", (2, 8, 1, 8), (3, 8, .65, 8), (6, 8, .8, 8), (7, 8, .4, 8)),
            song("0001", (2, 8, 1, 8), (3, 8, .7, 8), (6, 8, .85, 8)),
        ])
        self.assertEqual(profile["schema"], calibration.PROFILE_SCHEMA)
        self.assertEqual(set(calibration.validate_profile(profile)), {3, 6})
        self.assertAlmostEqual(calibration.apply_weight(profile, 3, 8), .675)
        self.assertAlmostEqual(calibration.apply_weight(profile, 6, 8), .825)
        self.assertEqual(calibration.apply_weight(profile, 2, 8), 1)
        self.assertEqual(calibration.apply_weight(profile, 7, 8), 1)

    def test_rejects_average_gain_that_hurts_one_title(self):
        profile = calibration.fit_profile([
            song("0001", (6, 8, .8, 12)), song("0002", (6, 8, .82, 12)),
            song("0003", (6, 8, 1, 12)),
        ])
        self.assertEqual(calibration.apply_weight(profile, 6, 8), 1)

    def test_picks_duration_split_when_both_bands_hold_up(self):
        profile = calibration.fit_profile([
            song("0001", (6, 6, .5, 6), (6, 7, .87, 6)),
            song("0002", (6, 6, .55, 6), (6, 8, .92, 6)),
        ])
        rule = calibration.validate_profile(profile)[6]
        self.assertNotIn("weight", rule)
        self.assertAlmostEqual(calibration.apply_weight(profile, 6, 6), .525)
        self.assertAlmostEqual(calibration.apply_weight(profile, 6, 7), .895)

    def test_does_not_split_when_duration_does_not_improve(self):
        profile = calibration.fit_profile([
            song("0001", (6, 5, .8, 6), (6, 7, .8, 6)),
            song("0002", (6, 6, .82, 6), (6, 8, .82, 6)),
        ])
        self.assertAlmostEqual(calibration.validate_profile(profile)[6]["weight"], .81)

    def test_has_no_duration_rule_if_one_band_has_little_evidence(self):
        profile = calibration.fit_profile([
            song("0001", (6, 5, .5, 6), (6, 7, .9, 6)),
            song("0002", (6, 6, .55, 6), (6, 8, .92, 1)),
        ])
        self.assertIn("weight", calibration.validate_profile(profile)[6])

    def test_excludes_stock_weights_that_depend_on_a_wide_clock_peak(self):
        first = song("0000", (6, 8, .8, 8), (6, 8, 1, 10))
        second = song("0001", (6, 8, .82, 8))
        for row in first["pairs"][8:]:
            row["reference_weight_stable"] = False
        profile = calibration.fit_profile([first, second])
        self.assertAlmostEqual(calibration.apply_weight(profile, 6, 8), .81)
        self.assertEqual(profile["evaluations"][5]["clips_by_song"], {"0000": 8, "0001": 8})

    def test_requires_two_well_formed_distinct_match_sets(self):
        good = song("0001", (6, 8, .8, 8))
        for documents in (None, [good], [good, good], [good, song("0002", (True, 8, .8, 8))],
                          [good, song("0002", (6, 8, float("nan"), 8))], [good, song("0002", (6, 0, .8, 8))]):
            with self.subTest(documents=documents), self.assertRaises(ValueError):
                calibration.fit_profile(documents)

    def test_profile_round_trips_and_rejects_invalid_rules(self):
        profile = calibration.fit_profile([song("0001", (6, 8, .8, 6)), song("0002", (6, 8, .85, 6))])
        saved = json.loads(json.dumps(profile, allow_nan=False))
        self.assertEqual(calibration.apply_weight(saved, 6, 8), calibration.apply_weight(profile, 6, 8))
        for invalid in ({**saved, "schema": "sifac-lip-calibration/99"},
                        {**saved, "rules": saved["rules"] * 2},
                        {**saved, "rules": [{"shape": 6, "short_weight": .8}]},
                        {**saved, "rules": [{"shape": 6, "weight": float("inf")}]}):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                calibration.apply_weight(invalid, 6, 8)


class LipClockTests(unittest.TestCase):
    @staticmethod
    def clocks(lags):
        randomizer = random.Random(29)
        region_size = 1500
        source = bytearray()
        for _ in range(6):
            region = bytes(randomizer.randrange(7) for _ in range(108))
            source.extend(b"\0" * 200 + b"".join(bytes([value]) * 10 for value in region) + b"\0" * 220)
        stock = bytearray(len(source) + 900)
        for region, lag in enumerate(lags):
            start = region * region_size + 200
            stop = start + 1080
            stock[start + lag : stop + lag] = source[start:stop]
        return [(source, stock)], len(source)

    def test_extends_the_clock_only_when_separate_song_regions_agree(self):
        grids, length = self.clocks([315] * 6)
        with self.assertRaises(_WeakCueClock):
            _clock(grids, length, None)
        offset, trace = _extended_clock(grids, length)
        self.assertEqual((offset, trace["validation_offset_frames"]), (315, 315))
        self.assertEqual(len(trace["windows"]), 6)

    def test_extended_clock_refuses_one_shift_for_different_edits(self):
        for lags in ([315, 555] * 3, [315, 315, 315, 675, 315, 315]):
            with self.subTest(lags=lags), self.assertRaises(_WeakCueClock):
                _extended_clock(*self.clocks(lags))

    def test_extended_reference_leaves_out_weights_sensitive_to_offset(self):
        source = [_Source(3, 2, 10, 22, 1), _Source(4, 2, 50, 62, 1)]
        stock = [_Stock("stable", 10., 22., 1, .8), _Stock("first", 46., 58., 1, .6),
                 _Stock("second", 55., 67., 1, .4)]
        pairs = _match(source, stock, 0, 1, 1)
        _mark_stable_weights(pairs, source, stock, 0, 0, 1, 1)
        self.assertEqual([row["reference_weight_stable"] for row in pairs], [True, False])
        raw = b"same original lyrics"
        comparison = {"song_id": "0010", "member_slots": {"1": 1}, "source_sha256": sha256(raw).hexdigest(),
                      "alignment": {"method": "cue-domain-extended"}, "pairs": pairs}
        self.assertEqual(_reference_weights(comparison, raw, 1, None), ("0010", {(1, 10, 12): .8}))
        pairs[1].pop("reference_weight_stable")
        with self.assertRaises(ValueError):
            _reference_weights(comparison, raw, 1, None)
        with self.assertRaises(ValueError):
            calibration.fit_profile([comparison, song("0020", (1, 8, .8, 8))])

    def test_reports_shared_and_individual_support_for_the_declared_cast(self):
        source = {
            11: [_Source(0, 1, 0, 12, 1), _Source(0, 2, 12, 24, 3), _Source(1, 2, 24, 36, 6)],
            12: [_Source(0, 1, 0, 12, 1), _Source(1, 3, 18, 24, 2), _Source(2, 3, 32, 38, 6)],
        }
        matches = [{"source_lane": 1, "source_event": 0},
                   {"source_lane": 2, "source_event": 0, "reference_weight_stable": False}]
        self.assertEqual(_member_coverage(source, 11, matches), {
            "common": {"source_cues": 1, "matched_cues": 1, "stable_reference_weights": 1},
            "coincident_personal": {"source_cues": 1, "matched_cues": 1, "stable_reference_weights": 0},
            "exclusive_personal": {"source_cues": 1, "matched_cues": 0, "stable_reference_weights": 0},
        })


class LipRepeatTests(unittest.TestCase):
    def test_stock_join_needs_touching_same_raw_pose_and_local_clock_evidence(self):
        source = [_Source(2, 2, 30, 42, 2), _Source(3, 2, 42, 54, 2)]
        stock = [_Stock("cab:1:0", 150., 162., 2, .8), _Stock("cab:1:1", 162., 174., 2, .7)]
        matches = _match(source, stock, 120, 1, 1)
        self.assertEqual(list(_stock_candidates(source, stock, 1, matches, 120)), [tuple(matches)])
        self.assertFalse(list(_stock_candidates(source, stock, 1, matches, 118)))
        self.assertFalse(list(_stock_candidates([source[0], source[1]._replace(shape=3)], stock, 1, matches, 120)))
        self.assertFalse(list(_stock_candidates(source, [stock[0], stock[1]._replace(start=163.)], 1, matches, 120)))
        matches[0]["reference_weight_stable"] = False
        self.assertFalse(list(_stock_candidates(source, stock, 1, matches, 120)))

    def test_repeat_edges_come_from_both_exact_source_clips_and_keep_outer_edges(self):
        source = [_Source(2, 2, 30, 42, 2), _Source(3, 2, 42, 54, 2)]
        stock = [_Stock("cab:1:0", 150., 162., 2, .8), _Stock("cab:1:1", 162., 174., 2, .7)]
        comparison = {"stock_sha256": "a" * 64, "pairs": _match(source, stock, 120, 1, 1),
                      "stock_repeat_joins": [{"member_id": 1, "shape": 2, "source_frame": 42,
                                              "left_target_clip": "cab:1:0", "right_target_clip": "cab:1:1",
                                              "ease_out_end": .7, "ease_in_start": .8}]}
        cues = [{"sourceShape": cue.shape, "sourceFrame": cue.start, "sourceDurationFrames": cue.stop - cue.start,
                 "start": cue.start/60, "duration": (cue.stop-cue.start)/60} for cue in source]
        weights = [{"weight": .8, "easeIn": .1, "easeOut": .1}, {"weight": .7, "easeIn": .1, "easeOut": .1}]
        edges = _reference_repeat_joins(comparison, 1)
        self.assertEqual(apply_repeat_joins(cues, weights, edges), 1)
        self.assertEqual(weights, [{"weight": .8, "easeIn": .1, "easeOut": .1, "easeOutEnd": .7},
                                   {"weight": .7, "easeIn": .1, "easeOut": .1, "easeInStart": .8}])
        comparison["stock_repeat_joins"][0]["right_target_clip"] = "cab:1:8"
        with self.assertRaises(ValueError):
            _reference_repeat_joins(comparison, 1)

    def test_source_capture_evidence_is_pinned_to_the_source_lyrics_and_singer(self):
        raw = b"original lyrics"
        document = {"schema": "sifac-lip-repeat-evidence/1", "captureSha256": "a" * 64,
                    "lyricsSha256": sha256(raw).hexdigest(), "performerId": 9,
                    "joins": [{"sourceShape": 6, "sourceFrame": 120, "easeOutEnd": 1., "easeInStart": 1.}]}
        self.assertEqual(_source_repeat_joins(json.dumps(document), raw, 9), {(6, 120): (1., 1.)})
        with self.assertRaises(ValueError):
            _source_repeat_joins(json.dumps(document), raw, 1)
        document["joins"][0]["easeInStart"] = float("nan")
        with self.assertRaises(ValueError):
            _source_repeat_joins(json.dumps(document), raw, 9)


if __name__ == "__main__":
    unittest.main()
