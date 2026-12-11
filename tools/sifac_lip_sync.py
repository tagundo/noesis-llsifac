"""Compare stock SIFAC and SIFAS lip cues and export a calibrated weight plan."""

import argparse
from functools import partial
from hashlib import sha256
import json
import math
from pathlib import Path
import re
import sys

from sifac_lip_calibration import apply_weight, fit_profile, reference_weight_is_stable, validate_profile
from sifac_performer_lanes import performer_lanes


PLAN_SCHEMA = "sifac-lip-plan/1"
FADE_PLAN_SCHEMA = "sifac-lip-plan/2"
REPEAT_PLAN_SCHEMA = "sifac-lip-plan/3"
_CUE_ID = ("sourceShape", "sourceFrame", "sourceDurationFrames")
_MAX_JSON_BYTES = 32 << 20
_STOCK_EASE_SECONDS = .1


def _member_slots(specification, *, destination_limit=12, example="1:3,9:7"):
    try:
        pairs = [tuple(map(int, pair.split(":"))) for pair in specification.split(",")]
        slots = dict(pairs)
    except ValueError as error:
        raise argparse.ArgumentTypeError(f"Use source-member:destination pairs, such as {example}.") from error
    if (len(slots) != len(pairs) or len(set(slots.values())) != len(slots)
            or any(not 1 <= member <= 99 or not 1 <= slot <= destination_limit for member, slot in slots.items())):
        raise argparse.ArgumentTypeError("Give each source member and destination exactly once.")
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
                         song_id=args.song_id, offset_frames=args.offset_frames, lyrics_lanes=args.lyric_lanes,
                         repeat_joins=args.repeat_joins)


def _calibrate(args):
    return fit_profile([json.loads(_read(path, _MAX_JSON_BYTES)) for path in args.pair])


def _reference_weights(document, lyrics_raw, performer_id, lyric_lane):
    if not isinstance(document, dict) or document.get("source_sha256") != sha256(lyrics_raw).hexdigest():
        raise ValueError("The stock comparison must come from the exact target SIFAC lyrics file.")
    song = document.get("song_id")
    slots = document.get("member_slots")
    key = str(performer_id)
    if (not isinstance(song, str) or not re.fullmatch(r"[0-9]{4}", song)
            or not isinstance(slots, dict) or key not in slots or not isinstance(document.get("pairs"), list)):
        raise ValueError("Choose a stock comparison with the same SIFAC song and performer.")
    _, default_lane = performer_lanes(performer_id)
    lanes = document.get("lyrics_lanes", {key: default_lane})
    resolved_lane = default_lane if lyric_lane is None else lyric_lane
    if not isinstance(lanes, dict) or lanes.get(key) != resolved_lane:
        raise ValueError("The selected lyrics lane differs from the one used for stock comparison.")
    weights = {}
    for row in document["pairs"]:
        if not isinstance(row, dict):
            raise ValueError("Stock cue comparison rows must be objects.")
        if row.get("member_id") != performer_id:
            continue
        cue = tuple(row.get(name) for name in ("shape", "source_start_frames", "duration_frames"))
        weight = row.get("weight")
        if (any(type(value) is not int for value in cue) or cue in weights or type(weight) not in (int, float)
                or not math.isfinite(weight) or not 0 <= weight <= 1):
            raise ValueError("The stock comparison has a duplicate cue or invalid measured weight.")
        weights[cue] = weight if reference_weight_is_stable(document, row) else None
    weights = {cue: weight for cue, weight in weights.items() if weight is not None}
    if not weights:
        raise ValueError("The stock comparison has no accepted matches for this performer.")
    return song, weights


def _small_i_geometry(raw, performer_id):
    geometry = json.loads(raw)
    if (not isinstance(geometry, dict) or geometry.get("schema") != "sifac-lip-geometry/1"
            or type(geometry.get("performerId")) is not int or geometry["performerId"] != performer_id
            or not isinstance(geometry.get("headSha256"), str)
            or not re.fullmatch(r"[0-9a-f]{64}", geometry["headSha256"])):
        raise ValueError("Choose a measured source mouth geometry file for the selected performer.")
    ratio = geometry.get("iSmallApertureRatio")
    if type(ratio) not in (int, float) or not math.isfinite(ratio) or not 0 < ratio < 1:
        raise ValueError("The measured small-I aperture ratio must be between zero and one.")
    return {"headSha256": geometry["headSha256"], "iSmallApertureRatio": ratio}


def _reference_repeat_joins(document, performer_id):
    joins = document.get("stock_repeat_joins")
    if not isinstance(joins, list):
        raise ValueError("Recompare this stock Timeline with --repeat-joins to use its measured repeat edges.")
    if not isinstance(document.get("stock_sha256"), str) or not re.fullmatch(r"[0-9a-f]{64}", document["stock_sha256"]):
        raise ValueError("The repeat edges need the source stock Timeline checksum.")
    matches = {row["target_clip"]: row for row in document["pairs"]
               if row.get("member_id") == performer_id and isinstance(row.get("target_clip"), str)
               and reference_weight_is_stable(document, row)}
    edges = {}
    for join in joins:
        if not isinstance(join, dict):
            raise ValueError("Stock repeat edges must be objects.")
        if join.get("member_id") != performer_id:
            continue
        shape, frame = join.get("shape"), join.get("source_frame")
        left_id, right_id = join.get("left_target_clip"), join.get("right_target_clip")
        values = join.get("ease_out_end"), join.get("ease_in_start")
        if (type(shape) is not int or type(frame) is not int or (shape, frame) in edges
                or not isinstance(left_id, str) or not isinstance(right_id, str)
                or any(type(value) not in (int, float) or not math.isfinite(value) or not .5 <= value <= 1. for value in values)):
            raise ValueError("The stock comparison has an invalid or duplicate repeat edge.")
        left, right = matches.get(left_id), matches.get(right_id)
        if (left is None or right is None or left["shape"] != shape or right["shape"] != shape
                or left["source_start_frames"] + left["duration_frames"] != frame or right["source_start_frames"] != frame):
            raise ValueError("The stock repeat edge must refer to both exact matched source cues.")
        edges[shape, frame] = values
    return edges


def _source_repeat_joins(raw, lyrics_raw, performer_id):
    document = json.loads(raw)
    if (not isinstance(document, dict) or document.get("schema") != "sifac-lip-repeat-evidence/1"
            or document.get("lyricsSha256") != sha256(lyrics_raw).hexdigest()
            or type(document.get("performerId")) is not int or document["performerId"] != performer_id
            or not isinstance(document.get("captureSha256"), str)
            or not re.fullmatch(r"[0-9a-f]{64}", document["captureSha256"])
            or not isinstance(document.get("joins"), list) or not document["joins"]):
        raise ValueError("Choose observed repeat edges for the exact original lyrics, source performer, and recorded capture.")
    edges = {}
    for row in document["joins"]:
        if not isinstance(row, dict):
            raise ValueError("Observed repeat edges must be objects.")
        shape, frame = row.get("sourceShape"), row.get("sourceFrame")
        values = row.get("easeOutEnd"), row.get("easeInStart")
        if (type(shape) is not int or not 1 <= shape <= 7 or type(frame) is not int or frame < 0
                or (shape, frame) in edges or any(type(value) not in (int, float) or not 0 <= value <= 1 for value in values)):
            raise ValueError("The source capture evidence has an invalid or duplicate repeat edge.")
        edges[shape, frame] = values
    return edges


def make_plan(lyrics_raw, calibration_raw, *, performer_id, audio_lead, duration, lyric_lane=None,
              stock_reference=False, stock_fades=False, small_i_geometry_raw=None, repeat_joins=False,
              source_repeat_evidence_raw=None):
    from webtools.core.sifac_native_lips import lyrics

    if (repeat_joins and not stock_reference) or (stock_reference and source_repeat_evidence_raw is not None):
        raise ValueError("Use --repeat-joins with --reference, or supply --repeat-join-evidence with --profile.")
    repeat_joins = repeat_joins or source_repeat_evidence_raw is not None
    stock_fades = stock_fades or repeat_joins
    document = json.loads(calibration_raw)
    if stock_reference:
        song, measured = _reference_weights(document, lyrics_raw, performer_id, lyric_lane)
        songs = [song]
    else:
        validate_profile(document)
        songs = document["songs"]
    lane_options = {} if lyric_lane is None else {"lyrics_lane": lyric_lane}
    cues = lyrics(lyrics_raw, performer_id=performer_id, audio_lead=audio_lead, duration=duration, **lane_options)
    if any(not all(key in cue for key in _CUE_ID) for cue in cues):
        raise ValueError("Use the ModTools revision that retains each original SIFAC lip cue identity.")
    small_i = _small_i_geometry(small_i_geometry_raw, performer_id) if small_i_geometry_raw is not None else None
    weights = []
    matched = 0
    for cue in cues:
        source_id = tuple(cue[key] for key in _CUE_ID)
        if stock_reference:
            weight = measured.get(source_id, 1.0)
            matched += source_id in measured
        else:
            weight = apply_weight(document, cue["sourceShape"], cue["sourceDurationFrames"])
        if small_i is not None and cue["sourceShape"] == 3 and (not stock_reference or source_id not in measured):
            weight *= small_i["iSmallApertureRatio"]
        row = {**{key: cue[key] for key in _CUE_ID}, "weight": weight}
        if stock_fades:
            ease = min(_STOCK_EASE_SECONDS, cue["duration"] / 2)
            row.update(easeIn=ease, easeOut=ease)
        weights.append(row)
    if stock_reference and not matched:
        raise ValueError("No measured stock cues remain within the selected source playback duration.")
    plan = {"schema": FADE_PLAN_SCHEMA if stock_fades else PLAN_SCHEMA, "lyricsSha256": sha256(lyrics_raw).hexdigest(),
            "performerId": performer_id, "audioLeadMs": audio_lead, "durationSeconds": duration,
            "cueWeights": weights, "calibration": {"sha256": sha256(calibration_raw).hexdigest(), "songs": songs}}
    if repeat_joins:
        from sifac_lip_repeats import apply_repeat_joins

        if stock_reference:
            edges = _reference_repeat_joins(document, performer_id)
            receipt = {"method": "sameSongStockEdges", "stockTimelineSha256": document["stock_sha256"]}
        else:
            edges = _source_repeat_joins(source_repeat_evidence_raw, lyrics_raw, performer_id)
            receipt = {"method": "sourceCaptureEdges", "sourceEvidenceSha256": sha256(source_repeat_evidence_raw).hexdigest()}
        count = apply_repeat_joins(cues, weights, edges)
        if not stock_reference and count != len(edges):
            raise ValueError("An observed repeat edge does not join two identical adjacent cues in this playback range.")
        plan["schema"] = REPEAT_PLAN_SCHEMA
        plan["repeatJoins"] = {**receipt, "count": count}
    if stock_reference:
        plan["matchedStockCues"] = matched
    if small_i is not None:
        plan["smallIGeometry"] = small_i
    if lyric_lane is not None:
        plan["lyricsLane"] = lyric_lane
    return plan


def _export(args):
    _use_modtools(args.modtools)
    from webtools.core.sifac_stage_timeline import MAX_FILE_BYTES

    calibration = args.reference or args.profile
    return make_plan(_read(args.lyrics, MAX_FILE_BYTES), _read(calibration, _MAX_JSON_BYTES),
                     performer_id=args.performer_id, audio_lead=args.audio_lead_ms,
                     duration=args.duration, lyric_lane=args.lyric_lane,
                     stock_reference=args.reference is not None, stock_fades=args.stock_fades,
                     small_i_geometry_raw=_read(args.small_i_geometry, _MAX_JSON_BYTES) if args.small_i_geometry else None,
                     repeat_joins=args.repeat_joins,
                     source_repeat_evidence_raw=_read(args.repeat_join_evidence, _MAX_JSON_BYTES) if args.repeat_join_evidence else None)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)

    compare = commands.add_parser("compare", help="Pair cue intervals from one matching pair of stock MVs.")
    compare.add_argument("--modtools", type=Path, required=True)
    compare.add_argument("--lyrics", type=Path, required=True, help="Original SIFAC lyric BTLB.")
    compare.add_argument("--stock-timeline", type=Path, required=True, help="Plaintext stock SIFAS Timeline UnityFS.")
    compare.add_argument("--song-id", required=True, help="SIFAC song ID, such as 0120.")
    compare.add_argument("--member-slots", type=_member_slots, required=True)
    compare.add_argument("--lyric-lanes", type=partial(_member_slots, destination_limit=100, example="11:2,12:3"),
                         help="Source member to raw personal lyrics lane, overriding the lane of the chara table.")
    compare.add_argument("--offset-frames", type=int, help="Measured SIFAS minus SIFAC offset at 60 Hz.")
    compare.add_argument("--repeat-joins", action="store_true", help="Read measured stock curve edges for supported same-vowel joins.")
    compare.set_defaults(run=_compare)

    calibrate = commands.add_parser("calibrate", help="Validate strength estimates against held-out songs.")
    calibrate.add_argument("--pair", type=Path, action="append", required=True, help="A stock comparison JSON.")
    calibrate.set_defaults(run=_calibrate)

    export = commands.add_parser("export", help="Prepare a lip-sync plan for one MV performer.")
    export.add_argument("--modtools", type=Path, required=True)
    export.add_argument("--lyrics", type=Path, required=True)
    strength = export.add_mutually_exclusive_group(required=True)
    strength.add_argument("--profile", type=Path, help="Cross-song calibration profile.")
    strength.add_argument("--reference", type=Path, help="Same-song stock pair JSON for per-cue strengths.")
    export.add_argument("--stock-fades", action="store_true", help="Add the validated smooth stock-style cue ramps.")
    export.add_argument("--repeat-joins", action="store_true",
                        help="Keep measured repeat edges from --reference for the same continuous blendshape head.")
    export.add_argument("--repeat-join-evidence", type=Path,
                        help="Repeat edges observed in a source capture, for a verified continuous blendshape head.")
    export.add_argument("--small-i-geometry", type=Path,
                        help="Measured source aperture ratio when the target head has no separate small-I pose.")
    export.add_argument("--performer-id", type=int, required=True)
    export.add_argument("--lyric-lane", type=int, help="Raw personal lyrics lane, overriding the lane of the chara table.")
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
