"""Describe original stage assets and song-command dependencies for native ports."""

from collections import Counter, defaultdict

from sifac_stage_resources import asset_binding


_STAGE_POST = {
    "fogData": ("stage_material_fog",),
    "colorCorrectionData": ("camera_color_correction",),
    "diffusionData": ("camera_diffusion", "camera_color_texture"),
    "dofData": ("camera_depth_of_field", "camera_color_texture", "camera_depth_texture"),
}


def _source_identity(record):
    fields = ("name", "memberPath", "sha256", "take", "fps", "endFrame")
    return {key: record[key] for key in fields if key in record}


def _attachments(models):
    nodes = defaultdict(list)
    for model in models:
        identity = _source_identity(model)
        for node in model["nodes"]:
            nodes[node["name"]].append({**node, "model": identity})
    return nodes


def _attachment_match(name, nodes):
    direct = nodes.get(name, ())
    if direct:
        return {"status": "resolved" if len(direct) == 1 else "ambiguous", "candidates": direct}
    prefix = [node for key, matches in nodes.items() if key.startswith(name) for node in matches]
    return {"status": "prefix_candidates" if prefix else "missing", "candidates": prefix}


def stage_contract(inputs, resources, timeline, source_post, gimmicks, laser):
    """Keep shared scene resources separate from the selected song's authored commands."""
    nodes = _attachments(resources["models"])
    stages = {key: [_source_identity(item) for item in rows]
              for key, rows in resources.items()}
    stages["props"] = [_source_identity(item) for item in inputs["props"]]
    takes = defaultdict(list)
    for take in resources["takes"]:
        takes[take["take"]].append(_source_identity(take))
    laser_records = {row["index"] for row in (laser or {}).get("records", ())}
    attached = []
    for item in (gimmicks or {}).get("descriptors", ()):
        row = {key: item[key] for key in ("ordinal", "name", "kind")}
        if item.get("clip"):
            row["take"] = {"name": item["clip"], **asset_binding(takes[item["clip"]])}
        if item.get("attachment"):
            name = item["attachment"]
            row["attachment"] = {"name": name, **_attachment_match(name, nodes)}
        if item["kind"] == 2 and item.get("index") is not None:
            index = item["index"]
            row["laserPreset"] = {"index": index, "status": "resolved" if index in laser_records else "missing"}
        if "effectRegistryId" in item:
            row["effect"] = {"registryId": item["effectRegistryId"], **item["effectAsset"]}
        attached.append(row)

    commands = []
    cue_links = (gimmicks or {}).get("ordinaryCueLinks", [])
    grouped = {(row["track_type"], row["track_index"], row["event_offset"]): row["descriptorStatus"]
               for row in cue_links}
    if timeline is not None:
        records = {row["offset"]: row for row in timeline["event_records"]}
        for track in timeline["tracks"]:
            kind, index = track["track_type"], track["track_index"]
            events = Counter((records[offset]["type"], grouped.get((kind, index, offset), "unmapped"))
                             for offset in track["event_offsets"])
            commands.append({"track_type": kind, "track_index": index,
                             "first_frame": track["first_frame"], "end_frame": track["end_frame"],
                             "commands": [{"opcode": opcode, "sourceBinding": binding, "count": count}
                                          for (opcode, binding), count in sorted(events.items())]})

    controls = {key: inputs[key] for key in ("gimmicks", "lighting", "laser") if inputs[key] is not None}
    post = [{"sourceSection": name, "requiredCapabilities": list(_STAGE_POST[name])}
            for name, values in (source_post or {}).get("sections", {}).items() if values.get("enabled", True)]
    return {"scene": {"assets": stages, "controls": controls, "attachments": attached, "post": post},
            "scenario": {"timeline": inputs["timeline"], "tracks": commands,
                         "ordinaryCueLinks": cue_links},
            "nativePlaybackEvidence": "unverified"}
