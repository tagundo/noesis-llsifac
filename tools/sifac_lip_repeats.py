"""Read and apply the two edge values at a same-vowel lip join."""

from math import isclose, isfinite


def _same_raw_touch(left, right):
    return left.shape == right.shape and left.stop == right.start


def _stock_candidates(source, stock, member, pairs, offset):
    matched = {(row["source_lane"], row["source_event"]): row for row in pairs
               if row["member_id"] == member and row.get("reference_weight_stable", True)}
    adjacent = {(left.clip, right.clip): left.stop for left, right in zip(stock, stock[1:])
                if left.index == right.index and isclose(left.stop, right.start, rel_tol=0., abs_tol=1e-5)}
    for left, right in zip(source, source[1:]):
        if not _same_raw_touch(left, right):
            continue
        old = matched.get((left.lane, left.event))
        new = matched.get((right.lane, right.event))
        if old is None or new is None:
            continue
        boundary = adjacent.get((old["target_clip"], new["target_clip"]))
        if boundary is not None and abs(boundary - left.stop - offset) <= 1.0:
            yield old, new


def _edge(clip, side):
    name = "In" if side == "in" else "Out"
    blend = clip[f"m_Blend{name}Duration"]
    duration = blend if blend >= 0 else clip[f"m_Ease{name}Duration"]
    if not isfinite(duration):
        return None
    if duration <= 0:
        return 1.0
    keys = clip[f"m_Mix{name}Curve"]["m_Curve"]
    if len(keys) < 2 or keys[0]["time"] != 0. or keys[-1]["time"] != 1.:
        return None
    value = keys[0 if side == "in" else -1]["value"]
    return value if isfinite(value) and .5 <= value <= 1. else None


def read_stock_repeat_joins(raw, source, stock, pairs, offset):
    """Read authored edge values for exact, supported same-song reference pairs."""
    import UnityPy

    candidates = [join for member, cues in source.items()
                  for join in _stock_candidates(cues, stock[member], member, pairs, offset)]
    if not candidates:
        return []
    environment = UnityPy.load(raw)
    objects = {f"{obj.assets_file.name.casefold()}:{obj.path_id}": obj for obj in environment.objects}
    tracks = {}
    joins = []
    for left, right in candidates:
        track, left_index = left["target_clip"].rsplit(":", 1)
        right_track, right_index = right["target_clip"].rsplit(":", 1)
        if track != right_track:
            continue
        if track not in tracks:
            tracks[track] = objects[track].read_typetree(check_read=True)["m_Clips"]
        old, new = (tracks[track][int(index)] for index in (left_index, right_index))
        exit_value, enter_value = _edge(old, "out"), _edge(new, "in")
        if exit_value is None or enter_value is None:
            continue
        joins.append({"member_id": left["member_id"], "shape": left["shape"],
                      "source_frame": right["source_start_frames"],
                      "left_target_clip": left["target_clip"], "right_target_clip": right["target_clip"],
                      "ease_out_end": exit_value, "ease_in_start": enter_value})
    return joins


def apply_repeat_joins(cues, cue_weights, measured_joins):
    """Keep source timing and set only the two inside edges of an exact join."""
    count = 0
    for index, (left, right) in enumerate(zip(cues, cues[1:])):
        seam = (right["sourceShape"], right["sourceFrame"])
        if (left["sourceShape"] != seam[0] or left["sourceFrame"] + left["sourceDurationFrames"] != seam[1]
                or not isclose(left["start"] + left["duration"], right["start"], rel_tol=0., abs_tol=1e-10)):
            continue
        values = measured_joins.get(seam)
        if values is None:
            continue
        cue_weights[index]["easeOutEnd"], cue_weights[index + 1]["easeInStart"] = values
        count += 1
    return count
