"""SIFAC chara to facial track and lyrics lane (eboot 0x5e80d0 per-lane chara table)."""

from hashlib import sha256
import os
from pathlib import Path
import re
import struct
import sys
import unittest
from unittest import mock
import zipfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import btl_parse
import sifac_lip_pairs
from sifac_lip_sync import _reference_weights
import sifac_native
from sifac_performer_lanes import performer_lanes, score_target_lane


# Written out from the eboot table rather than derived from the module: lane L in 2..12 names chara
# table[group][L]; the facial track ID is L - 1.
_GROUP_LANES = {0: (0, 0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 0, 0),
                1: (0, 0, 11, 12, 13, 14, 15, 16, 17, 18, 19, 21, 22)}
_EXPECTED = {chara: (lane - 1, lane) for table in _GROUP_LANES.values()
             for lane, chara in enumerate(table) if chara}
_REFUSED = (0, 10, 20, 23, 99, -1, True, 1., "1", None)


def chara_timeline(tracks=11):
    """Chara tracks 1..tracks, each with one tears command starting at frame 100 * track."""
    payload = struct.pack("<f", .5)
    record = btl_parse.EVENT.size + len(payload)
    descriptors = b"".join(struct.pack("<4I", 1, track, 2, 16 * (track - 1)) for track in range(1, tracks + 1))
    descriptors += struct.pack("<4I", btl_parse.TERMINATOR, 1, 0, 16 * tracks)
    cells = b"".join(struct.pack("<4I", 1, record * (track - 1), 0, record * (track - 1))
                     for track in range(1, tracks + 1))
    records = b"".join(struct.pack("<IIHHI", 100 * track, 60, 17, len(payload), 0) + payload
                       for track in range(1, tracks + 1))
    path = b"data\\live\\1234\\timeline\\chara\\sample.btl\0"
    source_offset = btl_parse.HEADER.size + len(descriptors) + len(cells) + len(records)
    header = struct.pack("<4s5I", b"BTL\0", tracks + 1, 2 * tracks, tracks, 1, source_offset - 20)
    return header + descriptors + cells + records + path


class PerformerLaneTests(unittest.TestCase):
    def test_every_chara_maps_to_its_table_lane(self):
        self.assertEqual(len(_EXPECTED), 20)
        for chara, expected in _EXPECTED.items():
            with self.subTest(chara=chara):
                self.assertEqual(performer_lanes(chara), expected)
        for chara in range(1, 10):
            with self.subTest(mus=chara):
                self.assertEqual(performer_lanes(chara), (chara, chara + 1))
        for chara in _REFUSED:
            with self.subTest(chara=chara), self.assertRaisesRegex(ValueError, "chara ID with its own timeline lane"):
                performer_lanes(chara)

    def test_score_targets_fold_onto_lanes_one_to_ten(self):
        # eboot 0x9a520: target 1..10 -> lane t, 11..20 -> lane t - 10, anything else -> no lane, so no
        # score row reaches lanes 11 and 12.
        expected = [(0, None), (1, 1), (2, 2), (9, 9), (10, 10), (11, 1), (12, 2), (19, 9), (20, 10), (21, None),
                    (22, None), (2 ** 32 - 1, None), (True, None), (2., None)]
        for target, lane in expected:
            with self.subTest(target=target):
                self.assertEqual(score_target_lane(target), lane)

    def test_facial_timeline_selects_the_charas_own_track(self):
        raw = chara_timeline()
        for chara, (track_id, _) in _EXPECTED.items():
            with self.subTest(chara=chara):
                track = btl_parse.read_performer_timeline(raw, performer_id=chara)
                self.assertEqual((track["id"], [row["sourceFrame"] for row in track["events"]]),
                                 (track_id, [100 * track_id]))
        for chara in _REFUSED:
            with self.subTest(chara=chara), self.assertRaisesRegex(ValueError, "own timeline lane"):
                btl_parse.read_performer_timeline(raw, performer_id=chara)

    def test_stock_comparison_defaults_to_the_charas_own_lyrics_lane(self):
        raw = b"same original lyrics"
        comparison = {"song_id": "1380", "member_slots": {"11": 1}, "source_sha256": sha256(raw).hexdigest(),
                      "pairs": [{"member_id": 11, "shape": 1, "source_start_frames": 10, "duration_frames": 12,
                                 "weight": .8}]}
        self.assertEqual(_reference_weights(comparison, raw, 11, None), ("1380", {(1, 10, 12): .8}))
        self.assertEqual(_reference_weights({**comparison, "lyrics_lanes": {"11": 2}}, raw, 11, None)[0], "1380")
        with self.assertRaisesRegex(ValueError, "lyrics lane differs"):
            _reference_weights({**comparison, "lyrics_lanes": {"11": 12}}, raw, 11, None)
        with self.assertRaisesRegex(ValueError, "lyrics lane differs"):
            _reference_weights(comparison, raw, 11, 12)
        with self.assertRaisesRegex(ValueError, "own timeline lane"):
            _reference_weights({**comparison, "member_slots": {"10": 1}}, raw, 10, None)

        class Stop(Exception):
            pass

        with mock.patch.object(sifac_lip_pairs, "_source_tracks", side_effect=Stop) as source:
            for slots, lanes in (({1: 1, 9: 2}, {1: 2, 9: 10}), ({11: 1, 21: 2, 22: 3}, {11: 2, 21: 11, 22: 12})):
                with self.subTest(slots=slots), self.assertRaises(Stop):
                    sifac_lip_pairs.compare_stock(raw, b"", slots, song_id="1380")
                self.assertEqual(source.call_args.args, (raw, lanes))
            with self.assertRaisesRegex(ValueError, "own timeline lane"):
                sifac_lip_pairs.compare_stock(raw, b"", {10: 1}, song_id="1380", lyrics_lanes={10: 11})


def _file(variable):
    path = os.environ.get(variable)
    return Path(path) if path and Path(path).is_file() else None


_SONGS = _file("SIFAC_TEST_SONG_ARCHIVE")


def _arc(data):
    if sifac_native.is_cmp_bytes(data):
        data = sifac_native.decompress_cmp(data)
    return {entry.name.casefold(): data[entry.offset:entry.offset + entry.size] for entry in sifac_native.parse_arc(data)}


@unittest.skipUnless(_SONGS, "Set SIFAC_TEST_SONG_ARCHIVE to the song pack zip.")
class OriginalSongLaneTests(unittest.TestCase):
    def test_every_cast_chara_reads_one_dense_facial_track(self):
        """The cast is the set of cNN_<song>.pac performer files, which equals the s_music_datas slots."""
        casts = {}
        with zipfile.ZipFile(_SONGS) as archive:
            for name in archive.namelist():
                if match := re.fullmatch(r"live/(\d{4})/c(\d+)_\1\.pac", name):
                    casts.setdefault(match[1], set()).add(int(match[2]))
            self.assertGreaterEqual(len(casts), 125)
            checked = 0
            for song, cast in sorted(casts.items()):
                with self.subTest(song=song, cast=sorted(cast)):
                    timeline = _arc(_arc(archive.read(f"live/{song}/{song}.pac"))["timeline.pac"])
                    faces = [data for name, data in timeline.items()
                             if re.fullmatch(rf"scene_chara_{song}_\d\d\.btlb", name)]
                    self.assertTrue(faces)
                    for raw in faces:
                        raw = sifac_native.decompress_cmp(raw) if sifac_native.is_cmp_bytes(raw) else raw
                        selected = set()
                        for chara in cast:
                            track = btl_parse.read_performer_timeline(raw, performer_id=chara)
                            self.assertEqual(track["id"], _EXPECTED[chara][0])
                            self.assertGreaterEqual(len(track["events"]), 26)
                            selected.add(track["id"])
                        self.assertEqual(len(selected), len(cast))
                        others = [sum(cell["edge"] for cell in track["cells"])
                                  for track in btl_parse.parse_btlb(raw, "chara")["tracks"]
                                  if track["track_index"] not in selected]
                        self.assertLessEqual(max(others, default=0), 2)
                    checked += len(cast)
            self.assertGreaterEqual(checked, 708)

    def test_original_face_commands_hold_the_eboot_field_domains(self):
        """op 17 is the 1400 layer's playback rate and op 21/22 carry gaze speed codes (btl_parse FACE_COMMANDS)."""
        seen = {17: set(), 21: set(), 22: set()}
        files = 0
        with zipfile.ZipFile(_SONGS) as archive:
            songs = sorted({match[1] for name in archive.namelist()
                            for match in [re.fullmatch(r"live/(\d{4})/\1\.pac", name)] if match})
            for song in songs:
                timeline = _arc(_arc(archive.read(f"live/{song}/{song}.pac"))["timeline.pac"])
                for name, raw in timeline.items():
                    if not re.fullmatch(rf"scene_chara_{song}_\d\d\.btlb", name):
                        continue
                    raw = sifac_native.decompress_cmp(raw) if sifac_native.is_cmp_bytes(raw) else raw
                    files += 1
                    for event in btl_parse.parse_btlb(raw, "chara")["events"]:
                        if event["type"] in seen:
                            values = event["face_command"]["values"]
                            seen[event["type"]].add(values["playbackRate" if event["type"] == 17 else "speed"])
        self.assertGreaterEqual(files, 125)
        self.assertEqual(seen, {17: {1.}, 21: {99, 100, 101}, 22: {99, 100, 101}})


if __name__ == "__main__":
    unittest.main()
