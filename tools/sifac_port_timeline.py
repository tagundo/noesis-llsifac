"""Apply authored SIFAC camera, lips and face to one SIFAS native Timeline."""

import argparse
from contextlib import suppress
from hashlib import sha256
import json
from pathlib import Path
import re
import sys

from sifac_bmarc import parse_bscam
from sifac_lip_sync import _read, _use_modtools


PLAN_SCHEMA = "sifac-native-timeline-port/1"
RECEIPT_SCHEMA = "sifac-native-timeline-receipt/1"
MAX_PLAN_BYTES = 8 << 20
MAX_NATIVE_BYTES = 32 << 20
MAX_SOURCE_TIMELINE_BYTES = 8 << 20


def _unique_fields(items):
    result = dict(items)
    if len(result) != len(items):
        raise ValueError("A port plan has duplicate JSON fields.")
    return result


def _json(raw):
    def reject_constant(value):
        raise ValueError(f"Invalid JSON number: {value}.")

    return json.loads(raw, object_pairs_hook=_unique_fields, parse_constant=reject_constant)


def _fields(value, name, required, optional=()):
    if (not isinstance(value, dict) or not set(required) <= value.keys()
            or value.keys() - set(required) - set(optional)):
        raise ValueError(f"Invalid {name} fields in the port plan.")
    return value


def _integer(value, minimum, maximum, name):
    if type(value) is not int or not minimum <= value <= maximum:
        raise ValueError(f"Choose an integer {name} from {minimum} to {maximum}.")
    return value


def _path(root, value, name):
    if not isinstance(value, str) or not value.strip() or "\0" in value:
        raise ValueError(f"Choose a {name} file.")
    return root / Path(value).expanduser()


def _read_identity(path, limit):
    raw = _read(path, limit)
    return raw, {"file": path.name, "bytes": len(raw), "sha256": sha256(raw).hexdigest()}


def _inputs(value, root, key, limit):
    return _read_identity(_path(root, value, key), limit)


def _clock(value):
    clock = _fields(value, "clock", ("audio_samples", "audio_rate", "audio_lead_ms"))
    rate = _integer(clock["audio_rate"], 1, 384_000, "audio sample rate")
    samples = _integer(clock["audio_samples"], 1, rate * 3600, "audio sample count")
    lead = _integer(clock["audio_lead_ms"], 0, 3_600_000, "audio lead in milliseconds")
    return {"audio_samples": samples, "audio_rate": rate, "audio_lead_ms": lead,
            "duration_seconds": samples / rate}


def _member_rows(value):
    if not isinstance(value, list) or len(value) > 12:
        raise ValueError("The port plan needs a list of up to 12 performers.")
    members, slots = set(), set()
    for row in value:
        _fields(row, "performer", ("source_member", "native_slot"), ("lips", "face"))
        member = _integer(row["source_member"], 1, 99, "source member ID")
        slot = _integer(row["native_slot"], 1, 12, "native member slot")
        if member in members or slot in slots or not ({"lips", "face"} & row.keys()):
            raise ValueError("Give each performer and native slot once, with lips or face inputs.")
        members.add(member)
        slots.add(slot)
    return value


def _parse_plan(raw):
    plan = _fields(_json(raw), "port plan", ("schema", "song_id", "clock"),
                   ("camera", "performers", "stage", "template_sha256"))
    if plan["schema"] != PLAN_SCHEMA:
        raise ValueError("Choose a sifac-native-timeline-port/1 plan.")
    if not isinstance(plan["song_id"], str) or not re.fullmatch(r"[0-9]{4}", plan["song_id"]):
        raise ValueError("Choose a four-digit source song ID.")
    members = _member_rows(plan.get("performers", []))
    if "camera" not in plan and not members:
        raise ValueError("Choose a camera, lips or face track to apply.")
    if "template_sha256" in plan and (not isinstance(plan["template_sha256"], str)
                                      or not re.fullmatch(r"[0-9a-f]{64}", plan["template_sha256"])):
        raise ValueError("Use a lowercase SHA-256 for template_sha256.")
    return plan, _clock(plan["clock"]), members


def _native_camera(tracks):
    bound = [row for row in tracks if row["kind"] == "camera"
             and (row.get("binding") or "").endswith("/Cameras/MainCamera")]
    if len(bound) == 1:
        return bound[0], []
    main = [row for row in bound if row["label"].startswith("CameraMotion/")]
    if len(main) == 1:
        offsets = [row for row in bound if row is not main[0]]
        if all(row["label"].startswith("CameraOffset/") and row["binding"] == main[0]["binding"]
               for row in offsets):
            return main[0], offsets
    raise ValueError("This native timeline needs one bound main camera track.")


def _camera(raw, name, spec, root, duration):
    from webtools.core import mv_studio_sifac_camera as camera
    from webtools.core import mv_studio_timeline as timeline

    _fields(spec, "camera", ("source", "start_frame"),
            ("axes", "forward", "meters_per_unit", "fov", "aspect"))
    source, identity = _inputs(spec["source"], root, "BSCAM camera", 16 << 20)
    start = _integer(spec["start_frame"], 0, 120_000, "camera source start frame")
    track = camera.build_track(
        source, parse_bscam=parse_bscam, track_id="sifac-source-camera", name="SIFAC BSCAM",
        timeline_start=0, source_start_frame=start, playback_duration=duration,
        source_axes=spec.get("axes", "right-handed-y-up-reflect-z"),
        source_forward=spec.get("forward", "negative-z"), meters_per_unit=spec.get("meters_per_unit", 1.),
        source_fov=spec.get("fov", "vertical-degrees"), source_aspect=spec.get("aspect"))
    if not track["events"]:
        raise ValueError("The BSCAM camera has no shots in this source window.")
    if duration - sum(shot["duration"] for shot in track["events"]) > 1 / 60 + 1e-7:
        raise ValueError("The BSCAM camera ends before the selected soundtrack window. Check the start frame and audio clock.")
    tracks = timeline.parse_timeline(raw, name)["tracks"]
    main, offsets = _native_camera(tracks)
    native = camera.bind_native_track(source, [main], track)
    replacements = {row["id"]: {**row, "muted": True} for row in offsets}
    replacements[native["id"]] = native
    updated = timeline.export_timeline(raw, name, [replacements.get(row["id"], row) for row in tracks])
    last = native["events"][-1]
    return updated, {"source": identity, "source_start_frame": start, "native_track": native["id"],
                     "muted_native_offset_tracks": [row["id"] for row in offsets],
                     "native_shots": len(native["events"]), "end_seconds": last["start"] + last["duration"]}


def _lips(raw, name, member, spec, root, clock):
    from webtools.core import mv_studio_timeline as timeline
    from webtools.core import sifac_native_lips as lips

    _fields(spec, "lips", ("lyrics", "plan"), ("lyrics_lane",))
    lyrics, lyrics_id = _inputs(spec["lyrics"], root, "lyrics BTLB", MAX_SOURCE_TIMELINE_BYTES)
    plan, plan_id = _inputs(spec["plan"], root, "lip calibration plan", MAX_PLAN_BYTES)
    performer = member["source_member"]
    lane = spec.get("lyrics_lane")
    if lane is not None:
        _integer(lane, 2, 100, "source lyrics lane")
    options = {"performer_id": performer, "audio_lead": clock["audio_lead_ms"],
               "duration": clock["duration_seconds"], "lyrics_lane": lane}
    cues = lips.lyrics(lyrics, **options)
    if not cues:
        raise ValueError(f"Source member {performer} has no lip-sync cues on this soundtrack clock.")
    calibrated = lips.apply_calibrated_plan(cues, _json(plan), lyrics_raw=lyrics, **options)
    parsed = timeline.parse_timeline(raw, name)
    updated, track = lips.export_native_track(raw, name, parsed, calibrated, member_slot=member["native_slot"])
    return updated, {"lyrics": lyrics_id, "plan": plan_id, "native_track": track["id"],
                     "native_cues": len(calibrated), "strength_changes": sum(cue["weight"] != 1 for cue in calibrated),
                     "eased_cues": sum(bool(cue.get("easeIn") or cue.get("easeOut")) for cue in calibrated),
                     "repeat_edges": sum("easeInStart" in cue or "easeOutEnd" in cue for cue in calibrated)}


def _face(raw, name, member, spec, root, clock):
    from sifac_face_sync import apply_plan, verify_inputs

    _fields(spec, "face", ("plan", "timeline", "presets"), ("face_motions",))
    encoded, identity = _inputs(spec["plan"], root, "face plan", MAX_PLAN_BYTES)
    plan = _json(encoded)
    timeline, _ = _inputs(spec["timeline"], root, "character BTLB", MAX_SOURCE_TIMELINE_BYTES)
    presets = _path(root, spec["presets"], "facial preset bank")
    motions = _path(root, spec["face_motions"], "facial motion bank") if "face_motions" in spec else None
    verify_inputs(plan, timeline, presets, performer_id=member["source_member"],
                  audio_lead=clock["audio_lead_ms"], duration=clock["duration_seconds"], face_motions=motions)
    updated, report = apply_plan(raw, name, plan, member_slot=member["native_slot"])
    return updated, {"plan": identity, "coverage": report}


def _stage(spec, root):
    from sifac_stage_audit import audit_stage, modtools_stage_decoders

    fields = ("timeline", "gimmicks", "lighting", "laser")
    _fields(spec, "stage", (), (*fields, "props", "assets", "archives", "mode"))
    files = {key: _path(root, spec[key], key) for key in fields if key in spec}
    sources = {}
    for field, limit in (("props", 32), ("assets", 256), ("archives", 32)):
        paths = spec.get(field, [])
        if not isinstance(paths, list) or len(paths) > limit:
            raise ValueError(f"Choose a list of up to {limit} source stage {field}.")
        sources[field] = [_path(root, path, field) for path in paths]
    return audit_stage(**files, **sources, mode=spec.get("mode", "port"), inspect_controls=True,
                       **modtools_stage_decoders())


def _track_map(raw, name):
    from webtools.core.mv_studio_timeline import parse_timeline

    return {track["id"]: track for track in parse_timeline(raw, name)["tracks"]}


def _readback(before, after, camera, members):
    if before.keys() != after.keys():
        raise ValueError("The rebuilt Timeline changes the original track identities.")
    allowed = set()
    if camera:
        track = camera["native_track"]
        allowed.add(track)
        shots = [clip for clip in after[track]["events"] if clip["duration"] > 0]
        if len(shots) != camera["native_shots"] or after[track].get("muted"):
            raise ValueError("The rebuilt Timeline is missing native camera shots.")
        offsets = camera["muted_native_offset_tracks"]
        if any(after[key] != {**before[key], "muted": True} for key in offsets):
            raise ValueError("The rebuilt Timeline does not preserve the muted donor camera offsets.")
        allowed.update(offsets)
        camera["additional_active_camera_tracks"] = [row["label"] for key, row in after.items()
                                                      if key != track and row["kind"] == "camera"
                                                      and not row.get("muted")
                                                      and any(event["duration"] > 0 for event in row["events"])]
    for member in members:
        if lips := member.get("lips"):
            track = lips["native_track"]
            allowed.add(track)
            cues = [clip for clip in after[track]["events"] if clip["duration"] > 0]
            if len(cues) != lips["native_cues"] or after[track].get("muted"):
                raise ValueError("The rebuilt Timeline is missing native lip-sync cues.")
        if face := member.get("face"):
            binding = f"/EntryPoint/Live/Members/Member{member['native_slot']}"
            cues = face["coverage"]
            for kind, count in (("eyes", len(cues["blinks"]) + len(cues["heldEyelids"])), ("gaze", len(cues["gaze"]))):
                if count:
                    tracks = [track for track in after.values() if track["kind"] == kind and track.get("binding") == binding]
                    if (len(tracks) != 1 or tracks[0].get("muted")
                            or sum(clip["duration"] > 0 for clip in tracks[0]["events"]) != count):
                        raise ValueError(f"The rebuilt Timeline is missing native {kind} cues for {binding}.")
                    allowed.add(tracks[0]["id"])
    changed = [key for key in before if before[key] != after[key]]
    if set(changed) - allowed:
        raise ValueError("The rebuilt Timeline changes an unrelated native track.")
    return [{"id": key, "label": after[key]["label"], "kind": after[key]["kind"],
             "binding": after[key].get("binding")} for key in changed]


def export_timeline(plan_path, template_path, modtools):
    """Return one native Timeline plus its source-clock and coverage receipt."""
    plan_path = Path(plan_path).expanduser().resolve(strict=True)
    template_path = Path(template_path).expanduser().resolve(strict=True)
    root = plan_path.parent
    plan_text, plan_identity = _read_identity(plan_path, MAX_PLAN_BYTES)
    plan, clock, members = _parse_plan(plan_text)
    raw, template_identity = _read_identity(template_path, MAX_NATIVE_BYTES)
    if "template_sha256" in plan and template_identity["sha256"] != plan["template_sha256"]:
        raise ValueError("The selected Timeline differs from the pinned destination template.")
    _use_modtools(Path(modtools))
    name = plan["song_id"]
    before = _track_map(raw, name)
    camera, results = None, []
    if "camera" in plan:
        raw, camera = _camera(raw, name, plan["camera"], root, clock["duration_seconds"])
    for member in members:
        result = {key: member[key] for key in ("source_member", "native_slot")}
        if "lips" in member:
            raw, result["lips"] = _lips(raw, name, member, member["lips"], root, clock)
        if "face" in member:
            raw, result["face"] = _face(raw, name, member, member["face"], root, clock)
        results.append(result)
    changed = _readback(before, _track_map(raw, name), camera, results)
    receipt = {"schema": RECEIPT_SCHEMA, "song_id": name, "plan": plan_identity, "template": template_identity,
               "clock": clock, "camera": camera, "performers": results,
               "source_stage": _stage(plan["stage"], root) if "stage" in plan else None,
               "changed_native_tracks": changed, "native_runtime_verified": False,
               "timeline": {"file": "timeline.unity3d", "bytes": len(raw), "sha256": sha256(raw).hexdigest()}}
    return raw, receipt


def _write(output, raw, receipt):
    report = (json.dumps(receipt, ensure_ascii=False, allow_nan=False, indent=2) + "\n").encode("utf-8")
    files = (("timeline.unity3d", raw), ("receipt.json", report))
    output.mkdir()
    created = []
    try:
        for name, contents in files:
            path = output / name
            with path.open("xb") as stream:
                created.append(path)
                stream.write(contents)
    except OSError:
        for path in created:
            with suppress(OSError):
                path.unlink()
        with suppress(OSError):
            output.rmdir()
        raise


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--plan", type=Path, required=True, help="sifac-native-timeline-port/1 JSON")
    parser.add_argument("--timeline", type=Path, required=True, help="plaintext SIFAS Timeline UnityFS template")
    parser.add_argument("--modtools", type=Path, required=True, help="SIFAS ModTools checkout")
    parser.add_argument("--output", type=Path, required=True, help="new folder for the native Timeline and receipt")
    args = parser.parse_args(argv)
    try:
        if args.output.exists() or args.output.is_symlink():
            raise ValueError("Choose a new output folder.")
        _write(args.output, *export_timeline(args.plan, args.timeline, args.modtools))
    except (ImportError, OSError, ValueError) as exc:
        parser.exit(1, f"{exc}\n")
    print(args.output / "receipt.json")


if __name__ == "__main__":
    main()
