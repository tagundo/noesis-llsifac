#!/usr/bin/env python3
"""Inspect an extracted SIFAC scene_chara or scene_stage BTLB file offline."""

import argparse
import json
import math
from pathlib import Path
import struct

HEADER = struct.Struct("<4s5I")
DESCRIPTOR = struct.Struct("<4I")
CELL = struct.Struct("<2I")
EVENT = struct.Struct("<IIHHI")
FACIAL = struct.Struct("<IBBHf")
FACE_COMMANDS = {
    10: ("preset", struct.Struct("<IBBBBf"),
         ("presetId", "controlId", "transitionIn", "transitionOut", "reserved", "playbackRate")),
    17: ("tears", struct.Struct("<f"), ("tearyStrength",)),
    21: ("gaze", struct.Struct("<BBBBI"), ("lookType", "eyeFacialId", "lookParamX", "lookParamY", "lookTarget")),
    22: ("eyeStrength", struct.Struct("<II"), ("eyeControlValue", "eyeFacialId")),
    49: ("eyeConfig", struct.Struct("<14f12s"), ()),
}
TERMINATOR = 0xFFFFFFFF
MAX_FILE_BYTES = 8 * 1024 * 1024


def _timeline_kind(source_path, requested):
    parts = source_path.replace("\\", "/").casefold().split("/")
    filename = parts[-1]
    matches = [kind for kind in ("chara", "stage")
               if kind in parts[:-1] or filename.startswith(f"scene_{kind}_")]
    if len(matches) > 1:
        raise ValueError("conflicting timeline kinds in the embedded source path")
    if not matches:
        if requested == "auto":
            raise ValueError("the embedded path doesn't identify a chara or stage timeline")
        return requested
    if requested != "auto" and requested != matches[0]:
        raise ValueError("the requested kind differs from the embedded source path")
    return matches[0]


def _descriptors(data, start, count, kind, cell_count):
    tracks, terminator = [], None
    for ordinal in range(count):
        row = DESCRIPTOR.unpack_from(data, start + ordinal * DESCRIPTOR.size)
        tag, index, cells, offset = row
        if tag == TERMINATOR:
            if ordinal != count - 1 or offset != cell_count * CELL.size:
                raise ValueError("invalid track-table terminator")
            terminator = row
            continue
        if kind == "chara" and (tag, index) != (1, ordinal + 1):
            raise ValueError("invalid chara track descriptor")
        if offset % CELL.size or offset // CELL.size + cells > cell_count:
            raise ValueError("a track cell range is outside the cell block")
        tracks.append(row)

    cursor = 0
    for offset, cells in sorted((row[3], row[2]) for row in tracks if row[2]):
        if offset != cursor:
            raise ValueError("track cell ranges overlap or leave gaps")
        cursor += cells * CELL.size
    if cursor != cell_count * CELL.size:
        raise ValueError("track cell ranges do not cover the cell block")
    return tracks, terminator


def _face_command(event, payload):
    name, layout, fields = FACE_COMMANDS[event["type"]]
    if len(payload) != layout.size:
        event["face_command_error"] = f"invalid {name} payload size"
        return
    values = layout.unpack(payload)
    if any(isinstance(value, float) and not math.isfinite(value) for value in values):
        event["face_command_error"] = f"non-finite {name} payload value"
        return
    decoded = dict(zip(fields, values))
    if name == "eyeStrength":
        decoded["eyeControlNormalizedValue"] = decoded["eyeControlValue"] / 100
    elif name == "eyeConfig":
        decoded = {"eyeConfigValues": list(values[:-1]), "eyeConfigTail": values[-1].hex()}
    event["face_command"] = {"kind": name, "values": decoded}


def _events(data, start, end, count, kind):
    events, cursor = {}, start
    for _ in range(count):
        if cursor + EVENT.size > end:
            raise ValueError("truncated event header")
        onset, length, event_type, payload_size, reserved = EVENT.unpack_from(data, cursor)
        next_record = cursor + EVENT.size + payload_size
        if next_record > end:
            raise ValueError("truncated event payload")
        payload = data[cursor + EVENT.size:next_record]
        event = {
            "offset": cursor - start, "start_frame": onset, "duration_frames": length,
            "type": event_type, "reserved": reserved, "payload_hex": payload.hex(),
        }
        if kind == "chara" and event_type in FACE_COMMANDS:
            _face_command(event, payload)
            if event_type == 10 and "face_command" in event:
                # Keep the historical inspection fields for JSON consumers. Use
                # face_command for the actual controller and transition fields.
                preset, control_id, field_u8, field_u16, field_f32 = FACIAL.unpack(payload)
                event["facial_fields"] = {
                    "preset_id": preset, "weight_percent": control_id,
                    "field_u8": field_u8, "field_u16": field_u16, "field_f32": field_f32,
                }
        events[cursor - start] = event
        cursor = next_record
    if cursor != end:
        raise ValueError("event records do not end at the source path")
    return events


def _track_cells(data, cell_base, descriptors, events):
    tracks, referenced = [], set()
    for tag, index, count, offset in descriptors:
        cells, edges = [], {}
        for ordinal in range(count):
            edge, event_offset = CELL.unpack_from(data, cell_base + offset + ordinal * CELL.size)
            if edge not in (0, 1) or event_offset not in events:
                raise ValueError("a track cell has an invalid edge or event offset")
            bit = 1 << edge
            prior = edges.get(event_offset, 0)
            if prior & bit:
                raise ValueError("a track repeats an event edge")
            edges[event_offset] = prior | bit
            cells.append({"edge": edge, "event_offset": event_offset})
        if any(mask != 3 for mask in edges.values()):
            raise ValueError("a track event is missing a start or end edge")
        referenced.update(edges)
        tracks.append({"track_type": tag, "track_index": index, "cell_offset": offset, "cells": cells})
    if len(referenced) != len(events):
        raise ValueError("the event block contains an unreferenced record")
    return tracks


def parse_btlb(data, kind="auto"):
    """Return authored records and raw bytes without inferring stage event meaning.

    Cell edge 1 starts a record and edge 0 ends it. Descriptor and event
    offsets are relative to their respective packed blocks.
    """
    if kind not in ("auto", "chara", "stage"):
        raise ValueError("unknown timeline kind")
    if not HEADER.size <= len(data) <= MAX_FILE_BYTES:
        raise ValueError("the BTLB file is too short or exceeds the inspection limit")
    magic, descriptor_count, cell_count, event_count, root_word, name_offset = HEADER.unpack_from(data)
    if magic != b"BTL\0" or root_word != 1 or descriptor_count == 0:
        raise ValueError("invalid BTLB header")
    source_start = 20 + name_offset
    cell_start = HEADER.size + descriptor_count * DESCRIPTOR.size
    event_start = cell_start + cell_count * CELL.size
    if not event_start <= source_start < len(data) or event_count * EVENT.size > source_start - event_start:
        raise ValueError("a BTLB table extends past the source path")
    if data.find(b"\0", source_start) != len(data) - 1 or source_start == len(data) - 1:
        raise ValueError("invalid embedded source path")
    source_path = data[source_start:-1].decode("ascii")
    detected = _timeline_kind(source_path, kind)
    descriptors, terminator = _descriptors(data, HEADER.size, descriptor_count, detected, cell_count)
    events = _events(data, event_start, source_start, event_count, detected)
    tracks = _track_cells(data, cell_start, descriptors, events)
    return {
        "timeline_kind": detected, "source_path": source_path,
        "descriptor_count": descriptor_count, "cell_count": cell_count,
        "event_count": event_count, "terminator": terminator,
        "tracks": tracks, "events": list(events.values()),
    }


def read_performer_timeline(data, *, performer_id):
    """Read one source performer in native binding order, with authored frame numbers."""
    if type(performer_id) is not int or not 1 <= performer_id <= 99:
        raise ValueError("Choose a valid SIFAC performer ID.")
    report = parse_btlb(data, "chara")
    tracks = [track for track in report["tracks"] if track["track_index"] == performer_id]
    if len(tracks) != 1:
        raise ValueError("The SIFAC facial timeline needs one track for the selected performer.")
    events = {row["offset"]: (index, row) for index, row in enumerate(report["events"])}
    selected = []
    for cell in tracks[0]["cells"]:
        if cell["edge"] == 0:
            continue
        index, event = events[cell["event_offset"]]
        if "face_command_error" in event:
            raise ValueError(f"Invalid facial command {event['type']} at frame {event['start_frame']}: "
                             f"{event['face_command_error']}.")
        row = {"index": index, "sourceFrame": event["start_frame"], "sourceDuration": event["duration_frames"],
               "opcode": event["type"], "flags": event["reserved"], "payload": event["payload_hex"]}
        if "face_command" in event:
            row["values"] = event["face_command"]["values"]
        selected.append(row)
    return {"kind": 1, "id": performer_id, "events": selected}


def gaze_strength_ranges(timeline):
    """Report type-22 gaze gain and authored expiry in source frames.

    The eye controller divides the first payload value by 100 on activation
    and restores its default of 1.0 on expiry. This control is independent
    of eyelids and other preset morphs.
    """
    commands = sorted((row for row in timeline["events"] if row["opcode"] == 22),
                      key=lambda row: (row["sourceFrame"], row["index"]))
    result, unsupported = [], []
    for command in commands:
        values = command["values"]
        frame = command["sourceFrame"]
        until = frame + command["sourceDuration"]
        gain = values["eyeControlValue"]
        if values.get("eyeFacialId") != 100 or not 0 <= gain <= 100 or until <= frame:
            unsupported.append(command["index"])
            continue
        result.append({"sourceEvent": command["index"], "startFrame": frame,
                       "endFrame": until, "strength": gain / 100})

    overlaps = set()
    for index, current in enumerate(result):
        for following in result[index + 1:]:
            if following["startFrame"] >= current["endFrame"]:
                break
            overlaps.update((current["sourceEvent"], following["sourceEvent"]))
    return [row for row in result if row["sourceEvent"] not in overlaps], sorted(set(unsupported) | overlaps)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("input", type=Path, help="extracted scene_chara or scene_stage BTLB file")
    parser.add_argument("--kind", choices=("auto", "chara", "stage"), default="auto",
                        help="expected timeline kind (default: read the embedded path)")
    parser.add_argument("--json", action="store_true", help="write the full report to standard output")
    parser.add_argument("--limit", type=int, default=20, help="limit events in the text summary")
    args = parser.parse_args(argv)
    if args.limit < 0:
        parser.error("--limit must be nonnegative")
    try:
        with args.input.open("rb") as stream:
            report = parse_btlb(stream.read(MAX_FILE_BYTES + 1), args.kind)
    except (OSError, ValueError) as exc:
        parser.error(f"{args.input}: {exc}")
    if args.json:
        print(json.dumps(report, indent=2, allow_nan=False))
        return
    print(f"{report['timeline_kind']}: {len(report['tracks'])} tracks, "
          f"{report['cell_count']} cells, {report['event_count']} events")
    for event in report["events"][:args.limit]:
        print(f"frame {event['start_frame']:5} duration {event['duration_frames']:5} "
              f"type {event['type']:3} payload {event['payload_hex']}")


if __name__ == "__main__":
    main()
