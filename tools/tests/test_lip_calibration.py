"""Synthetic tests for evidence gates and native lip weight dispatch."""

import json
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import sifac_lip_calibration as calibration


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


if __name__ == "__main__":
    unittest.main()
