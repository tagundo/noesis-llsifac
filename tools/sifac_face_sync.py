"""Transfer verified SIFAC gaze and eye cues into an original SIFAS Timeline."""

import argparse
from collections import Counter
from copy import copy, deepcopy
from hashlib import sha256
import json
from lzma import LZMAError
from pathlib import Path
import re
from struct import error as StructError
import sys
from zlib import error as ZlibError

from btl_parse import FACE_COMMANDS, MAX_FILE_BYTES, gaze_strength_ranges, read_performer_timeline


PLAN_SCHEMA = "sifac-face-plan/1"
_NATIVE_BINDINGS = frozenset({100, 104, 105, 115, 125})
_MOTION_NAME = re.compile(r"mot_([0-9]{2})_.+_facial_([0-9]{3})(?:_.+)?\.(?:bmarc|bma)", re.IGNORECASE)
_MAX_ASSET_BYTES = 96 << 20


def _read(path, limit):
    with path.open("rb") as stream:
        raw = stream.read(limit + 1)
    if not 0 < len(raw) <= limit:
        raise ValueError(f"The input {path.name} is empty or too large.")
    return raw


def _arc(raw):
    import sifac_native
    from webtools.core import sifac_stage_source

    try:
        return sifac_stage_source._arc(raw, sifac_native)
    except (StructError, LZMAError, ZlibError) as error:
        raise ValueError("A SIFAC facial archive is truncated or corrupt.") from error


def load_presets(path):
    """Read the original preset table directly or from an extracted common PAC."""
    raw = _read(path, _MAX_ASSET_BYTES)
    if not raw.startswith((b"ARC\0", b"cmp\0")):
        return raw
    entries = _arc(raw)
    if "character_common.pac" in entries:
        entries = _arc(entries["character_common.pac"])
    if "facial_preset_datas.bin" not in entries:
        raise ValueError("The SIFAC common archive has no facial_preset_datas.bin.")
    return entries["facial_preset_datas.bin"]


def _eye_ids(index_map):
    if (not isinstance(index_map, dict) or any(type(source) is not int or source not in _NATIVE_BINDINGS
            or type(index) is not int or not 1 <= index < (1 << 31) for source, index in index_map.items())):
        raise ValueError("Use verified eye pose pairs for SIFAC facial IDs 100, 104, 105, 115, or 125.")
    if index_map.get(100, 1) != 1:
        raise ValueError("The native ordinary blink binder needs the verified closed-eye index 1.")


def load_eye_bindings(path, performer_id, index_map):
    """Resolve explicit eye mappings against a character PAC, motion PAC or extracted directory."""
    _eye_ids(index_map)
    if not index_map:
        return {}
    if path is None:
        raise ValueError("Choose the source performer's SIFAC facial motions.")
    if path.is_dir():
        motions = ((item.name, item) for item in path.rglob("*") if item.is_file())
    else:
        entries = _arc(_read(path, _MAX_ASSET_BYTES))
        if "motion.pac" in entries:
            entries = _arc(entries["motion.pac"])
        motions = entries.items()
    selected = {}
    for name, motion in motions:
        match = _MOTION_NAME.fullmatch(name)
        if not match or int(match[1]) != performer_id or int(match[2]) not in index_map:
            continue
        facial_id = int(match[2])
        if facial_id in selected:
            raise ValueError(f"Several original facial motions match SIFAC facial ID {facial_id}.")
        raw = _read(motion, _MAX_ASSET_BYTES) if isinstance(motion, Path) else motion
        if raw.startswith(b"BMAR104\0"):
            candidates = [entry for entry in _arc(raw[8:]).values() if entry.startswith(b"ANHD")]
            if len(candidates) != 1:
                raise ValueError(f"The SIFAC facial motion {name} needs one original BMA.")
            raw, = candidates
        selected[facial_id] = (index_map[facial_id], raw)
    if missing := sorted(index_map.keys() - selected.keys()):
        raise ValueError(f"Missing facial motions for performer {performer_id}, facial IDs {missing}.")
    return selected


def _gaze_strength_intervals(timeline, gaze, *, audio_lead, duration):
    original, unsupported = gaze_strength_ranges(timeline)
    lead = audio_lead / 1000
    ranges = [{**row, "start": lead + row["startFrame"] / 60, "stop": min(duration, lead + row["endFrame"] / 60)}
              for row in original if lead + row["startFrame"] / 60 < duration]
    if not ranges:
        return gaze, set(), unsupported
    derived, applied = [], set()
    for cue in gaze:
        start, stop = cue["start"], cue["stop"]
        if stop - start <= 1e-9:
            continue
        active = [row for row in ranges if min(stop, row["stop"]) - max(start, row["start"]) > 1e-9]
        if not active:
            derived.append(cue)
            continue
        edges = sorted({start, stop, *(max(start, row["start"]) for row in active),
                        *(min(stop, row["stop"]) for row in active)})
        for left, right in zip(edges, edges[1:]):
            if right - left <= 1e-9:
                continue
            middle = (left + right) / 2
            control = next((row for row in active if row["start"] <= middle < row["stop"]), None)
            segment = {**cue, "start": left, "stop": right}
            if control is not None:
                segment["weightForDirection"] = cue.get("weightForDirection", 1.) * control["strength"]
                segment["sourceStrengthEvent"] = control["sourceEvent"]
                applied.add(control["sourceEvent"])
            derived.append(segment)
    return derived, applied, unsupported


def _lower_right_gaze(timeline, eyes, *, audio_lead, duration):
    """Project the source lower-right fixed target onto the stock right and down inputs."""
    commands = [row for row in timeline["events"] if row["opcode"] == 21]
    expected = {"lookType": 2, "eyeFacialId": 100, "lookParamX": 3, "lookParamY": 0, "lookTarget": 0}
    lead = audio_lead / 1000
    result = []
    for row, first, last in eyes._active_gaze(commands):
        if row["values"] != expected:
            continue
        start, stop = lead + first / 60, min(duration, lead + last / 60)
        if start < stop:
            result.extend({"sourceEvent": row["index"], "start": start, "stop": stop,
                           "target": target, "weightForDirection": .5} for target in (33, 32))
    return result


def _unmapped(timeline, presets, blinks, held, gaze, *, audio_lead, duration):
    blink_starts = {cue["start"] for cue in blinks}
    events = timeline["events"]
    lead = audio_lead / 1000
    blink_sources = {}
    for row in sorted(events, key=lambda event: event["index"]):
        start = lead + row["sourceFrame"] / 60
        if (row["opcode"] == 10 and start in blink_starts
                and any(pose["facialId"] == 100 for pose in presets[row["values"]["presetId"]])):
            blink_sources[start] = row["index"]
    bound_eyes = {event: 100 for event in blink_sources.values()}
    bound_eyes.update((cue["sourceEvent"], cue["sourceFacialId"]) for cue in held)
    bound_gaze = {cue["sourceEvent"] for cue in gaze}
    bound_strength = {cue["sourceStrengthEvent"] for cue in gaze if "sourceStrengthEvent" in cue}
    result = []
    for row in events:
        opcode, event = row["opcode"], row["index"]
        if opcode not in FACE_COMMANDS:
            continue
        kind = FACE_COMMANDS[opcode][0]
        if opcode == 10:
            poses = presets[row["values"]["presetId"]]
            unmapped = [pose for pose in poses if pose["facialId"] != bound_eyes.get(event)]
            if not unmapped:
                continue
            reason = "unmappedPresetComponents"
        elif opcode == 21:
            if event in bound_gaze:
                continue
            reason = "noNativeGazeInterval"
        elif opcode == 22:
            if event in bound_strength:
                continue
            reason = "noVerifiedNativeGazeStrengthBinding"
        else:
            reason = "noVerifiedNativeBinding"
        if lead + row["sourceFrame"] / 60 >= duration:
            reason = "outsidePlayback"
        item = {**row, "kind": kind, "reason": reason}
        if opcode == 10:
            item["components"] = unmapped
        result.append(item)
    return result


def make_plan(timeline_raw, presets_raw, *, performer_id, audio_lead, duration, eye_bindings=None, face_bank=None):
    """Prepare a per-performer face plan with original timing and per-command coverage."""
    from webtools.core import sifac_native_eye_binding as eyes, sifac_native_face as face

    eye_bindings = {} if eye_bindings is None else eye_bindings
    if not isinstance(eye_bindings, dict) or any(
            not isinstance(binding, (list, tuple)) or len(binding) != 2 or not isinstance(binding[1], bytes)
            for binding in eye_bindings.values()):
        raise ValueError("Supply each verified native eye index with its original SIFAC BMA data.")
    if eye_bindings and (not isinstance(face_bank, str) or not face_bank.strip()):
        raise ValueError("Identify the destination face bank used to verify the supplied eye indices.")
    if not hasattr(eyes, "held_eyelid_cues"):
        raise ValueError("Choose SIFAS ModTools with corrected gaze and held-eyelid support (8556785 or newer).")
    indices = {facial_id: index for facial_id, (index, _) in eye_bindings.items()}
    _eye_ids(indices)
    timeline = read_performer_timeline(timeline_raw, performer_id=performer_id)
    presets = face.read_presets(presets_raw)
    unknown = {row["values"]["presetId"] for row in timeline["events"] if row["opcode"] == 10} - presets.keys()
    if unknown:
        raise ValueError(f"The SIFAC performer references missing facial presets {sorted(unknown)}.")
    animations = {facial_id: face.read_morph_animation(raw) for facial_id, (_, raw) in eye_bindings.items()}
    clock = {"audio_lead": audio_lead, "duration": duration}
    gaze, gaze_coverage = eyes.gaze_cues(timeline, **clock)
    if any(row["opcode"] == 21 and row["values"].get("lookParamX") == 3 for row in timeline["events"]):
        additional = _lower_right_gaze(timeline, eyes, **clock)
        if additional:
            added = len({cue["sourceEvent"] for cue in additional})
            gaze = sorted([*gaze, *additional], key=lambda cue: cue["start"])
            gaze_coverage = {**gaze_coverage, "boundCommands": gaze_coverage["boundCommands"] + added,
                             "unsupportedCommands": gaze_coverage["unsupportedCommands"] - added,
                             "nativeIntervals": len(gaze)}
    gaze, strengths, unsupported = _gaze_strength_intervals(timeline, gaze, **clock)
    if strengths or unsupported:
        gaze_coverage = {**gaze_coverage, "nativeIntervals": len(gaze),
                         "boundStrengthCommands": len(strengths), "unsupportedStrengthCommands": len(unsupported)}
    blinks, blink_coverage = [], {}
    if 100 in animations:
        blinks, blink_coverage = eyes.blink_cues(timeline, presets, animations[100], **clock)
    held, held_coverage = [], {}
    held_indices = {facial_id: index for facial_id, index in indices.items() if facial_id != 100}
    if held_indices:
        held, held_coverage = eyes.held_eyelid_cues(timeline, presets, animations, held_indices, **clock)
    unmapped = _unmapped(timeline, presets, blinks, held, gaze, **clock)
    coverage = {
        "sourceCommands": dict(Counter(FACE_COMMANDS[row["opcode"]][0] for row in timeline["events"]
                                       if row["opcode"] in FACE_COMMANDS)),
        "boundOrdinaryBlinks": len(blinks), "boundHeldEyelids": len(held), "boundGazeIntervals": len(gaze),
        "unmappedCommands": dict(Counter(row["kind"] for row in unmapped if row["reason"] != "outsidePlayback")),
        "outsidePlayback": sum(row["reason"] == "outsidePlayback" for row in unmapped),
        "ordinaryBlink": blink_coverage, "heldEyelid": held_coverage, "gaze": gaze_coverage,
    }
    return {"schema": PLAN_SCHEMA, "performerId": performer_id, "audioLeadMs": audio_lead, "durationSeconds": duration,
            "timelineSha256": sha256(timeline_raw).hexdigest(), "presetsSha256": sha256(presets_raw).hexdigest(),
            "destinationFaceBank": face_bank,
            "eyeBindings": {str(source): {"nativeIndex": index, "sha256": sha256(raw).hexdigest()}
                            for source, (index, raw) in sorted(eye_bindings.items())},
            "blinks": blinks, "heldEyelids": held, "gaze": gaze, "coverage": coverage, "unmapped": unmapped}


def verify_inputs(plan, timeline_raw, presets_path, *, performer_id, audio_lead, duration, face_motions=None):
    """Reproduce a saved plan from its original face assets and shared soundtrack clock."""
    if not isinstance(plan, dict) or plan.get("schema") != PLAN_SCHEMA:
        raise ValueError("Choose a supported SIFAC face plan.")
    if (plan.get("performerId") != performer_id or plan.get("audioLeadMs") != audio_lead
            or plan.get("durationSeconds") != duration or plan.get("timelineSha256") != sha256(timeline_raw).hexdigest()):
        raise ValueError("The face plan does not match the character timeline, performer, or soundtrack clock.")
    presets = load_presets(presets_path)
    if plan.get("presetsSha256") != sha256(presets).hexdigest():
        raise ValueError("The face plan does not match the original facial presets.")
    bindings = plan.get("eyeBindings")
    if not isinstance(bindings, dict) or any(
            key not in {str(source) for source in _NATIVE_BINDINGS} or not isinstance(binding, dict)
            for key, binding in bindings.items()):
        raise ValueError("The face plan has invalid source eye pose evidence.")
    indices = {int(source): binding.get("nativeIndex") for source, binding in bindings.items()}
    expected = make_plan(timeline_raw, presets, performer_id=performer_id, audio_lead=audio_lead, duration=duration,
                         eye_bindings=load_eye_bindings(face_motions, performer_id, indices),
                         face_bank=plan.get("destinationFaceBank"))
    if json.dumps(plan, sort_keys=True, allow_nan=False) != json.dumps(expected, sort_keys=True, allow_nan=False):
        raise ValueError("The face plan differs from the verified cues or source eye motions. Export it again.")


def _extend_gaze(raw, track_id, slots):
    """Clone local stock gaze slots when source strength splits the donor clips."""
    import UnityPy
    from webtools.core.mv_studio_timeline import extend_camera_preloads

    environment = UnityPy.load(raw)
    path_id = int(track_id.rsplit(":", 1)[1])
    track, = [obj for obj in environment.objects if obj.path_id == path_id]
    file = track.assets_file
    tree = track.read_typetree(check_read=True)
    clips = tree["m_Clips"]
    if not clips:
        raise ValueError("The native gaze lane needs a stock clip template for the additional intervals.")
    template = clips[0]
    pointer = template["m_Asset"]
    if pointer["m_FileID"] or template["m_AnimationCurves"]["m_PathID"]:
        raise ValueError("Choose a local stock gaze clip with no custom animation.")
    playable = file.objects[pointer["m_PathID"]]
    state = playable.read_typetree(check_read=True)
    if not {"target", "weightForDirection", "m_Script"} <= state.keys():
        raise ValueError("The native gaze clip does not use the stock playable fields.")
    preload, = [obj for obj in file.objects.values() if obj.type.name == "AssetBundle"]
    bundle = preload.read_typetree(check_read=True)
    available, links = 1, []
    for _ in range(slots - len(clips)):
        while available in file.objects:
            available += 1
        new = copy(playable)
        new.path_id = available
        file.objects[available] = new
        ref = {"m_FileID": 0, "m_PathID": available}
        slot = deepcopy(template)
        slot.update(m_Asset=ref, m_Start=0., m_Duration=0.)
        clips.append(slot)
        links.append(ref)
    extend_camera_preloads(bundle, links)
    preload.save_typetree(bundle)
    track.save_typetree(tree)
    return environment.file.save(packer="lz4")


def apply_plan(native_raw, native_name, plan, *, member_slot):
    """Apply the result of make_plan and return the timeline and its coverage receipt."""
    from webtools.core import mv_studio_timeline, sifac_native_eye_binding as eyes

    if type(member_slot) is not int or not 1 <= member_slot <= 12:
        raise ValueError("Choose a native SIFAS member slot from 1 to 12.")
    if not isinstance(plan, dict) or plan.get("schema") != PLAN_SCHEMA:
        raise ValueError("Use a face plan created by this version of the converter.")
    blinks, held, gaze = (plan[key] for key in ("blinks", "heldEyelids", "gaze"))
    if not (blinks or held or gaze):
        raise ValueError("The face plan contains no supported cues to apply.")
    input_digest = sha256(native_raw).hexdigest()
    tracks = mv_studio_timeline.parse_timeline(native_raw, native_name)["tracks"]
    binding = f"/EntryPoint/Live/Members/Member{member_slot}"
    if any("weightForDirection" in cue for cue in gaze):
        selected, = [track for track in tracks if track["kind"] == "gaze" and track.get("binding") == binding]
        if len(gaze) > len(selected["events"]):
            native_raw = _extend_gaze(native_raw, selected["id"], len(gaze))
            tracks = mv_studio_timeline.parse_timeline(native_raw, native_name)["tracks"]
    replacement = {}
    if blinks or held:
        eye = eyes._bind(tracks, "eyes", blinks, member_slot)
        replacement[eye["id"]] = eye
    if gaze:
        # A donor may retain a muted gaze lane. The native exporter can
        # enable it once the binder has replaced its clips with source cues.
        available = [{**track, "muted": False}
                     if track["kind"] == "gaze" and track.get("binding") == binding else track
                     for track in tracks]
        look = eyes._bind(available, "gaze", gaze, member_slot)
        for event, cue in zip(look["events"], gaze):
            if "weightForDirection" in cue:
                event["values"]["weightForDirection"] = cue["weightForDirection"]
        replacement[look["id"]] = look
    output = mv_studio_timeline.export_timeline(
        native_raw, native_name, [replacement.get(track["id"], track) for track in tracks])
    if blinks:
        output = eyes._write_eye_curves(output, eye["id"], enumerate(blinks))
    if held:
        output = eyes.add_held_eyelids(output, native_name, cues=held, member_slot=member_slot)
    return output, {**plan, "memberSlot": member_slot, "inputSha256": input_digest,
                    "outputSha256": sha256(output).hexdigest()}


def _write_json(path, document):
    with path.open("x", encoding="utf-8") as output:
        json.dump(document, output, ensure_ascii=False, allow_nan=False, indent=2)
        output.write("\n")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    export = commands.add_parser("export", help="Report source face cues and verified native mappings.")
    apply = commands.add_parser("apply", help="Write verified face cues to a native SIFAS Timeline.")
    for command in (export, apply):
        command.add_argument("--modtools", type=Path, required=True, help="Root of the SIFAS ModTools checkout.")
        command.add_argument("--timeline", type=Path, required=True, help="Original SIFAC scene_chara BTLB.")
        command.add_argument("--presets", type=Path, required=True, help="Facial preset BIN or SIFAC common PAC.")
        command.add_argument("--performer-id", type=int, required=True)
        command.add_argument("--audio-lead-ms", type=int, required=True)
        command.add_argument("--duration", type=float, required=True, help="Measured native playback duration in seconds.")
        command.add_argument("--face-motions", type=Path, help="SIFAC character/motion PAC or extracted motion directory.")
        command.add_argument("--eye", type=int, nargs=2, metavar=("SIFAC_ID", "SIFAS_INDEX"), action="append", default=[],
                             help="Explicit source pose and verified destination eye index. Repeat for each verified pose.")
        command.add_argument("--face-bank", help="Identity of the destination face bank used to verify --eye mappings.")
        command.add_argument("--output", type=Path, required=True)
    apply.add_argument("--native-timeline", type=Path, required=True, help="Plaintext SIFAS Unity Timeline bundle.")
    apply.add_argument("--member-slot", type=int, required=True)
    apply.add_argument("--report", type=Path, help="Write coverage and input/output digests to this JSON file.")
    args = parser.parse_args(argv)
    try:
        root = args.modtools.resolve(strict=True)
        if not (root / "webtools/core/sifac_native_eye_binding.py").is_file():
            raise ValueError("Choose a SIFAS ModTools checkout with native gaze and eye binding (8556785 or newer).")
        sys.path.insert(0, str(root))
        indices = dict(args.eye)
        if len(indices) != len(args.eye):
            raise ValueError("Choose only one native index per source eye pose.")
        plan = make_plan(_read(args.timeline, MAX_FILE_BYTES), load_presets(args.presets),
                         performer_id=args.performer_id, audio_lead=args.audio_lead_ms, duration=args.duration,
                         eye_bindings=load_eye_bindings(args.face_motions, args.performer_id, indices),
                         face_bank=args.face_bank)
        if args.command == "export":
            _write_json(args.output, plan)
        else:
            if args.report and (args.report.resolve() == args.output.resolve() or args.report.exists()):
                raise ValueError("Choose a separate, unused output path for the coverage report.")
            native = _read(args.native_timeline, _MAX_ASSET_BYTES)
            output, receipt = apply_plan(native, args.native_timeline.name, plan, member_slot=args.member_slot)
            with args.output.open("xb") as stream:
                stream.write(output)
            if args.report:
                _write_json(args.report, receipt)
            print(json.dumps(plan["coverage"], ensure_ascii=False, allow_nan=False))
    except (ImportError, OSError, ValueError) as error:
        parser.exit(1, f"{error}\n")
    print(args.output)


if __name__ == "__main__":
    main()
