"""Compare stock SIFAC and SIFAS lip cues and export a calibrated weight plan."""

import argparse
from hashlib import sha256
import json
from pathlib import Path
import sys

from sifac_lip_calibration import apply_weight, fit_profile, validate_profile


PLAN_SCHEMA = "sifac-lip-plan/1"
_CUE_ID = ("sourceShape", "sourceFrame", "sourceDurationFrames")
_MAX_JSON_BYTES = 32 << 20


def _member_slots(specification):
    try:
        pairs = [tuple(map(int, pair.split(":"))) for pair in specification.split(",")]
        slots = dict(pairs)
    except ValueError as error:
        raise argparse.ArgumentTypeError("Use source-member:stock-slot pairs, such as 1:3,9:7.") from error
    if (len(slots) != len(pairs) or len(set(slots.values())) != len(slots)
            or any(not 1 <= member <= 99 or not 1 <= slot <= 12 for member, slot in slots.items())):
        raise argparse.ArgumentTypeError("Give each source member and stock slot exactly once.")
    return slots


def _read(path, limit):
    if not path.is_file():
        raise ValueError(f"Choose a readable input file for {path.name}.")
    with path.open("rb") as source:
        data = source.read(limit + 1)
    if not 0 < len(data) <= limit:
        raise ValueError(f"The input {path.name} is empty or too large.")
    return data


def _use_modtools(path):
    root = path.resolve(strict=True)
    if not (root / "webtools/core/sifac_native_lips.py").is_file():
        raise ValueError("Choose the root of the SIFAS ModTools checkout.")
    sys.path.insert(0, str(root))


def _compare(args):
    _use_modtools(args.modtools)
    from sifac_lip_pairs import compare_stock
    from webtools.core.model_viewer import MAX_SOURCE_BYTES
    from webtools.core.sifac_stage_timeline import MAX_FILE_BYTES

    return compare_stock(_read(args.lyrics, MAX_FILE_BYTES), _read(args.stock_timeline, MAX_SOURCE_BYTES), args.member_slots,
                         song_id=args.song_id, offset_frames=args.offset_frames)


def _calibrate(args):
    return fit_profile([json.loads(_read(path, _MAX_JSON_BYTES)) for path in args.pair])


def make_plan(lyrics_raw, profile_raw, *, performer_id, audio_lead, duration):
    from webtools.core.sifac_native_lips import lyrics

    profile = json.loads(profile_raw)
    validate_profile(profile)
    cues = lyrics(lyrics_raw, performer_id=performer_id, audio_lead=audio_lead, duration=duration)
    if any(not all(key in cue for key in _CUE_ID) for cue in cues):
        raise ValueError("Use the ModTools revision that retains each original SIFAC lip cue identity.")
    weights = [
        {**{key: cue[key] for key in _CUE_ID},
         "weight": apply_weight(profile, cue["sourceShape"], cue["sourceDurationFrames"])}
        for cue in cues
    ]
    return {"schema": PLAN_SCHEMA, "lyricsSha256": sha256(lyrics_raw).hexdigest(),
            "performerId": performer_id, "audioLeadMs": audio_lead, "durationSeconds": duration,
            "cueWeights": weights, "calibration": {"sha256": sha256(profile_raw).hexdigest(),
                                                    "songs": profile["songs"]}}


def _export(args):
    _use_modtools(args.modtools)
    from webtools.core.sifac_stage_timeline import MAX_FILE_BYTES

    return make_plan(_read(args.lyrics, MAX_FILE_BYTES), _read(args.profile, _MAX_JSON_BYTES), performer_id=args.performer_id,
                     audio_lead=args.audio_lead_ms, duration=args.duration)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)

    compare = commands.add_parser("compare", help="Pair cue intervals from one matching pair of stock MVs.")
    compare.add_argument("--modtools", type=Path, required=True)
    compare.add_argument("--lyrics", type=Path, required=True, help="Original SIFAC lyric BTLB.")
    compare.add_argument("--stock-timeline", type=Path, required=True, help="Plaintext stock SIFAS Timeline UnityFS.")
    compare.add_argument("--song-id", required=True, help="SIFAC song ID, such as 0120.")
    compare.add_argument("--member-slots", type=_member_slots, required=True)
    compare.add_argument("--offset-frames", type=int, help="Measured SIFAS minus SIFAC offset at 60 Hz.")
    compare.set_defaults(run=_compare)

    calibrate = commands.add_parser("calibrate", help="Validate strength estimates against held-out songs.")
    calibrate.add_argument("--pair", type=Path, action="append", required=True, help="A stock comparison JSON.")
    calibrate.set_defaults(run=_calibrate)

    export = commands.add_parser("export", help="Prepare a weight plan for one MV performer.")
    export.add_argument("--modtools", type=Path, required=True)
    export.add_argument("--lyrics", type=Path, required=True)
    export.add_argument("--profile", type=Path, required=True)
    export.add_argument("--performer-id", type=int, required=True)
    export.add_argument("--audio-lead-ms", type=int, required=True, help="Score lead used in the native Timeline.")
    export.add_argument("--duration", type=float, required=True, help="Measured music duration in seconds.")
    export.set_defaults(run=_export)

    for command in (compare, calibrate, export):
        command.add_argument("--output", type=Path, required=True)

    args = parser.parse_args(argv)
    try:
        result = args.run(args)
        with args.output.open("x", encoding="utf-8") as output:
            json.dump(result, output, ensure_ascii=False, allow_nan=False, indent=2)
            output.write("\n")
    except (ImportError, OSError, ValueError) as error:
        parser.exit(1, f"{error}\n")
    print(args.output)


if __name__ == "__main__":
    main()
