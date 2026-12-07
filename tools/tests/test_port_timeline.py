"""Test shared soundtrack clocks and native Timeline write scope."""

from copy import deepcopy
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from sifac_port_timeline import PLAN_SCHEMA, _parse_plan, _readback, _write


def port_plan():
    return {
        "schema": PLAN_SCHEMA, "song_id": "0550",
        "clock": {"audio_samples": 5090015, "audio_rate": 44100, "audio_lead_ms": 3664},
        "camera": {"source": "camera.bscam", "start_frame": 600},
        "performers": [{"source_member": 1, "native_slot": 1, "face": {}}],
    }


def track(kind, name):
    return {
        "id": name, "label": name, "kind": kind, "muted": False,
        "binding": "/EntryPoint/Live/Members/Member1", "events": [{"duration": 1}],
    }


class TimelinePortTests(unittest.TestCase):
    def test_shared_clock_and_duplicate_slots(self):
        plan = port_plan()
        _, clock, _ = _parse_plan(json.dumps(plan))
        self.assertEqual(clock["duration_seconds"], 5090015 / 44100)
        plan["performers"].append({"source_member": 2, "native_slot": 1, "lips": {}})
        with self.assertRaisesRegex(ValueError, "each performer and native slot once"):
            _parse_plan(json.dumps(plan))
        plan = port_plan()
        plan["clock"]["audio_rate"] = True
        with self.assertRaisesRegex(ValueError, "integer audio sample rate"):
            _parse_plan(json.dumps(plan))

    def test_gaze_only_export_preserves_eyes_and_other_actors(self):
        before = {name: track(kind, name) for kind, name in (("eyes", "eyes"), ("gaze", "gaze"), ("stage", "lights"))}
        after = deepcopy(before)
        after["gaze"]["events"] = [{"duration": 1, "target": 34}]
        member = {"native_slot": 1, "face": {"coverage": {"blinks": [], "heldEyelids": [], "gaze": [{}]}}}
        self.assertEqual([change["id"] for change in _readback(before, after, None, [member])], ["gaze"])
        after["eyes"]["muted"] = True
        with self.assertRaisesRegex(ValueError, "unrelated native track"):
            _readback(before, after, None, [member])
        after["gaze"]["events"] = []
        with self.assertRaisesRegex(ValueError, "missing native gaze cues"):
            _readback(before, after, None, [member])

    def test_existing_output_is_preserved(self):
        with TemporaryDirectory() as root:
            output = Path(root) / "result"
            _write(output, b"timeline", {"native_runtime_verified": False})
            with self.assertRaises(FileExistsError):
                _write(output, b"replacement", {})
            self.assertEqual((output / "timeline.unity3d").read_bytes(), b"timeline")
            self.assertFalse(json.loads((output / "receipt.json").read_text())["native_runtime_verified"])


if __name__ == "__main__":
    unittest.main()
