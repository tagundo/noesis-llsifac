"""Record authored SIFAC stage inputs and timing for a separate native import."""

import argparse
from collections import Counter
from hashlib import sha256
import json
import math
from pathlib import Path
from struct import pack, unpack

from btl_parse import MAX_FILE_BYTES, parse_btlb


SCHEMA = "sifac-stage-audit/1"
_GROUP_SELECTOR = 299
# ModTools' verified ordinary PS4 stage program uses this track.
_ORDINARY_GROUP_TRACK = (3, 1)
_MAX_LIGHTING_BYTES = 1 << 20


def _identity(path, size, digest):
    return {"name": path.name, "bytes": size, "sha256": digest}


def _file_identity(value):
    path = Path(value)
    if not path.is_file():
        raise ValueError("Choose a readable source file.")
    digest, size = sha256(), 0
    with path.open("rb") as stream:
        for data in iter(lambda: stream.read(64 * 1024), b""):
            digest.update(data)
            size += len(data)
    if not size:
        raise ValueError("The source file is empty.")
    return _identity(path, size, digest.hexdigest())


def _record_file(value, role, issues):
    if value is None:
        return None
    try:
        return _file_identity(value)
    except (OSError, ValueError) as error:
        issues.append({"role": role, "name": Path(value).name, "detail": getattr(error, "strerror", None) or str(error)})
        return None


def _light_controls(value, identity, decode, issues):
    if identity is None or decode is None:
        return None
    path = Path(value)
    try:
        with path.open("rb") as stream:
            raw = stream.read(_MAX_LIGHTING_BYTES + 1)
        if len(raw) > _MAX_LIGHTING_BYTES:
            raise ValueError("The source stage LGT exceeds the inspection limit.")
        if _identity(path, len(raw), sha256(raw).hexdigest()) != identity:
            raise ValueError("The source stage LGT changed before inspection.")
        sections = decode(raw)["sections"]
        diffusion = sections.get("diffusionData", {})
        words = diffusion.get("words", [])
        if len(words) == 4:
            step, parameter, parameter2 = unpack("<3f", pack("<3I", *words[:3]))
            if all(map(math.isfinite, (step, parameter, parameter2))):
                # These are the PS4 CPU renderer's destinations. The shader
                # equations for both diffusion parameters are still unknown.
                diffusion = {**diffusion, "textureStepPixels": step, "diffusionParamW": parameter,
                             "diffusionParam2X": parameter2, "tintRgb8": list(pack("<I", words[3])[:3])}
                sections = {**sections, "diffusionData": diffusion}
        return sections
    except (OSError, ValueError) as error:
        issues.append({"role": "lighting", "name": path.name, "detail": getattr(error, "strerror", None) or str(error)})
        return None


def _inspect_timeline(raw, *, name, mode, issues):
    parsed = parse_btlb(raw, "stage")
    records = {record["offset"]: record for record in parsed["events"]}
    tracks = []
    groups = []
    for track in parsed["tracks"]:
        kind, index = track["track_type"], track["track_index"]
        events = [records[cell["event_offset"]] for cell in track["cells"] if cell["edge"] == 1]
        tracks.append({
            "track_type": kind, "track_index": index, "event_offsets": [event["offset"] for event in events],
            "first_frame": min((event["start_frame"] for event in events), default=None),
            "end_frame": max((event["start_frame"] + event["duration_frames"] for event in events), default=None),
        })
        ordinary = (kind, index) == _ORDINARY_GROUP_TRACK
        for event in events:
            if event["type"] != _GROUP_SELECTOR:
                continue
            if len(event["payload_hex"]) != 8:
                if mode == "port" and ordinary:
                    issues.append({"role": "timeline", "name": name,
                                   "detail": "Unrecognized stage group payload size.", "event_offset": event["offset"]})
                continue
            groups.append({
                "track_type": kind, "track_index": index, "event_offset": event["offset"],
                "start_frame": event["start_frame"], "duration_frames": event["duration_frames"],
                "group": int.from_bytes(bytes.fromhex(event["payload_hex"]), "little"), "ordinary": ordinary,
            })
    if mode == "port" and not any(group["ordinary"] for group in groups):
        issues.append({"role": "timeline", "name": name, "detail": "No recognized ordinary stage group cues."})
    counts = Counter(record["type"] for record in records.values())
    return {"source_path": parsed["source_path"], "event_count": len(records),
            "opcode_counts": [{"opcode": opcode, "count": count} for opcode, count in sorted(counts.items())],
            "tracks": tracks, "event_records": list(records.values()), "cue_groups": groups}


def audit_stage(timeline=None, *, gimmicks=None, lighting=None, laser=None, props=(), mode="port", source_fps=60,
                lighting_decoder=None):
    """Collect source evidence and report stage problems independently of other MV work.

    The stage mode records the user's intended source or stock stage. This
    inventory does not install a stage or certify native assets or playback.
    The timing stays on the source frame grid for the target composer's clock.
    """
    if (mode not in ("port", "stock") or type(source_fps) not in (int, float)
            or not math.isfinite(source_fps) or source_fps <= 0):
        raise ValueError("Choose a port or stock stage and a positive source frame rate.")
    issues = []
    identity = track_report = None
    if timeline is not None:
        path = Path(timeline)
        try:
            if not path.is_file():
                raise ValueError("Choose a readable source stage timeline.")
            with path.open("rb") as source:
                raw = source.read(MAX_FILE_BYTES + 1)
            if len(raw) > MAX_FILE_BYTES:
                raise ValueError("The source stage timeline exceeds the inspection limit.")
            identity = _identity(path, len(raw), sha256(raw).hexdigest())
            track_report = _inspect_timeline(raw, name=path.name, mode=mode, issues=issues)
        except (OSError, ValueError) as error:
            issues.append({"role": "timeline", "name": path.name, "detail": getattr(error, "strerror", None) or str(error)})
    elif mode == "port":
        issues.append({"role": "timeline", "detail": "A source stage timeline is needed to plan source cues."})

    inputs = {"timeline": identity, "gimmicks": _record_file(gimmicks, "gimmicks", issues),
              "lighting": _record_file(lighting, "lighting", issues), "laser": _record_file(laser, "laser", issues),
              "props": [artifact for path in props if (artifact := _record_file(path, "prop", issues)) is not None]}
    report = {"schema": SCHEMA, "mode": mode, "clock": {"unit": "source_frames", "fps": source_fps},
              "inputs": inputs, "timeline": track_report, "issues": issues, "nativeVerified": False}
    if lighting_decoder is not None and lighting is not None:
        report["source_lighting_controls"] = _light_controls(lighting, inputs["lighting"], lighting_decoder, issues)
    return report


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--timeline", type=Path)
    parser.add_argument("--gimmicks", type=Path)
    parser.add_argument("--lighting", type=Path, help="decoded source light_data.lgt")
    parser.add_argument("--laser", type=Path)
    parser.add_argument("--prop", type=Path, action="append", default=[])
    parser.add_argument("--mode", choices=("port", "stock"), default="port")
    parser.add_argument("--modtools", type=Path, help="SIFAS ModTools checkout for decoding source LGT controls")
    args = parser.parse_args(argv)
    decoder = None
    if args.modtools is not None:
        from sifac_lip_sync import _use_modtools

        try:
            _use_modtools(args.modtools)
            from webtools.core.sifac_stage_lighting import parse_stage_light_data
        except (OSError, ImportError, ValueError) as error:
            parser.exit(1, f"{error}\n")
        decoder = parse_stage_light_data
    report = audit_stage(args.timeline, gimmicks=args.gimmicks, lighting=args.lighting,
                         laser=args.laser, props=args.prop, mode=args.mode, lighting_decoder=decoder)
    print(json.dumps(report, ensure_ascii=False, allow_nan=False, indent=2))


if __name__ == "__main__":
    main()
