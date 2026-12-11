"""Pair unmodified SIFAC lyric cues with authored stock SIFAS lip clip weights."""

from __future__ import annotations

from array import array
from bisect import bisect_left, bisect_right
from hashlib import sha256
from math import ceil
import re
from struct import Struct
from typing import NamedTuple

from sifac_performer_lanes import performer_lanes


FPS = 60
_SEARCH = 270
_EXTENDED_SEARCH = 900
_STEP = 3
_MAX_FRAMES = FPS * 3600
_POSE = (0, 1, 2, 2, 3, 4, 5, 6)  # SIFAC I-small shares the stock SIFAS I pose.
_NAMED = dict(zip("aiueonm", (1, 2, 3, 4, 5, 6, 6)))
_BINDING = re.compile(r"/EntryPoint/Live/Members/Member([1-9][0-9]*)\Z")
_SOURCE_PAYLOAD = Struct("<Ii")
_CUE_GROUPS = ("common", "coincident_personal", "exclusive_personal")


class _Source(NamedTuple):
    event: int
    lane: int
    start: int
    stop: int
    shape: int


class _Stock(NamedTuple):
    clip: str
    start: float
    stop: float
    index: int
    weight: float


class _WeakCueClock(ValueError):
    """The first clock search did not have enough support for weight transfer."""


def _source_tracks(raw, member_lanes):
    from webtools.core.sifac_stage_timeline import read_timeline

    tracks = {}
    wanted = {1, *member_lanes.values()}
    for track in read_timeline(raw):
        lane = track["id"]
        if track["kind"] != 15 or lane not in wanted:
            continue
        if lane in tracks:
            raise ValueError("The original SIFAC lyrics have an ambiguous member track.")
        cues = []
        for event in track["events"]:
            if event["opcode"] != 5:
                continue
            payload = bytes.fromhex(event["payload"])
            if len(payload) != _SOURCE_PAYLOAD.size:
                raise ValueError("A SIFAC lip cue has an invalid payload.")
            shape, _syllable_offset = _SOURCE_PAYLOAD.unpack(payload)
            start = event["sourceFrame"]
            end = start + event["sourceDuration"]
            if not 1 <= shape <= 7 or end > _MAX_FRAMES:
                raise ValueError("A SIFAC lip cue has an invalid pose or source time.")
            if end > start:
                cues.append(_Source(event["index"], lane, start, end, shape))
        tracks[lane] = cues
    absent = sorted(set(member_lanes.values()) - tracks.keys())
    if absent:
        names = ", ".join(map(str, absent))
        raise ValueError(f"SIFAC personal lyrics lanes {names} are absent. Specify the original lanes with --lyric-lanes.")
    result = {}
    for member, lane in member_lanes.items():
        personal = tracks[lane]
        common = [cue for cue in tracks.get(1, ())
                  if not any(own.start < cue.stop and cue.start < own.stop for own in personal)]
        result[member] = sorted(personal + common, key=lambda cue: (cue.start, cue.event))
    return result


def _stock_tracks(raw, member_slots):
    from webtools.core.mv_studio_timeline import parse_timeline

    slot_members = {slot: member for member, slot in member_slots.items()}
    timeline = parse_timeline(raw, "untouched stock SIFAS MV")
    result = {}
    for track in timeline["tracks"]:
        if track["nativeClass"] != "MemberLipSyncTrack" or track["muted"]:
            continue
        binding = _BINDING.fullmatch(track.get("binding") or "")
        member = slot_members.get(int(binding[1])) if binding else None
        if member is None:
            continue
        if member in result:
            raise ValueError("A selected SIFAS member has ambiguous active stock lip tracks.")
        cues = []
        for event in track["events"]:
            values = event["values"]
            weight = values.get("weight", 0.)
            duration = event["duration"]
            if values.get("playableClass") != "MemberLipSyncClip" or duration <= 0 or not 0 < weight <= 1:
                continue
            index = values["index"] or _NAMED.get((values.get("paramName") or "").lower(), 0)
            start = event["start"] * FPS
            end = (event["start"] + duration) * FPS
            if not 0 <= start < end <= _MAX_FRAMES:
                raise ValueError("A stock SIFAS lip clip has invalid timing.")
            cues.append(_Stock(event["id"], start, end, index, weight))
        result[member] = sorted(cues, key=lambda cue: (cue.start, cue.clip))
    if result.keys() != member_slots.keys():
        raise ValueError("The stock SIFAS Timeline does not bind each selected member's lip track.")
    return result, timeline["duration"]


def _grids(source, stock, source_end, stock_end):
    grids = []
    for member, cues in source.items():
        raw = bytearray(source_end)
        for cue in cues:
            raw[cue.start:cue.stop] = bytes([_POSE[cue.shape]]) * (cue.stop - cue.start)
        native = bytearray(stock_end)
        maximum = array("f", [0.]) * stock_end
        for cue in stock[member]:
            for frame in range(round(cue.start), round(cue.stop)):
                if cue.weight > maximum[frame]:
                    maximum[frame] = cue.weight
                    native[frame] = cue.index if 1 <= cue.index <= 6 else 0
        grids.append((raw, native))
    return grids


def _score(grids, start, end, lag, step):
    matched = both = either = 0
    for source, stock in grids:
        for frame in range(start, end, step):
            shifted = frame + lag
            a = source[frame]
            b = stock[shifted] if 0 <= shifted < len(stock) else 0
            either += bool(a or b)
            if a and b:
                both += 1
                matched += a == b
    return _clock_score(lag, matched, both, either)


def _clock_score(lag, matched, both, either):
    return {"offset_frames": lag, "same_vowel": matched, "both_active": both, "either_active": either,
            "same_per_both": matched / both if both else None,
            "same_per_either": matched / either if either else 0.}


def _clock(grids, end, offset):
    ranges = [(0, end), (0, end // 3), (end // 3, 2 * end // 3), (2 * end // 3, end)]
    step = max(_STEP, ceil(end * len(grids) / 30_000))
    trace = {"method": "supplied" if offset is not None else "cue-domain",
             "sample_every_frames": step, "windows": []}
    search = range(-_SEARCH, _SEARCH + 1, _STEP)
    full_scores = []
    for start, stop in ranges:
        scores = [_score(grids, start, stop, lag, step) for lag in search] if offset is None else []
        if stop == end and start == 0:
            full_scores = scores
        best = max(scores, key=lambda row: (row["same_per_either"], -abs(row["offset_frames"]))) if scores else None
        trace["windows"].append({"source_frames": [start, stop], "best": best,
                                 "zero": _score(grids, start, stop, 0, step)})
    if offset is None:
        best = trace["windows"][0]["best"]
        offset = best["offset_frames"]
        if abs(offset) == _SEARCH:
            raise _WeakCueClock("Cue alignment reaches the short search boundary.")
        # Adjacent lattice points define the same peak. Compare against genuinely different lags.
        distant = max(row["same_per_either"] for row in full_scores if abs(row["offset_frames"] - offset) >= 12)
        if (best["same_per_both"] or 0.) < .5 or best["same_per_either"] - distant < .02:
            raise _WeakCueClock("Stock lip cues do not form a distinct clock in the short search.")
    for (start, stop), window in zip(ranges, trace["windows"]):
        window["selected"] = _score(grids, start, stop, offset, step)
    if trace["method"] == "cue-domain":
        supported = sum(window["selected"]["same_vowel"] >= 24 for window in trace["windows"][1:])
        if supported < 2:
            raise _WeakCueClock("The stock lip clock needs matching vowels in multiple timeline regions.")
    return offset, trace


def _distinct_peak(scores):
    best = max(scores, key=lambda row: (row["same_per_either"], -abs(row["offset_frames"])))
    remote_score = max(row["same_per_either"] for row in scores if abs(row["offset_frames"] - best["offset_frames"]) >= 12)
    return best, best["same_per_either"] - remote_score


def _has_window_support(score):
    return score["same_vowel"] >= 24 and (score["same_per_both"] or 0.) >= .5


def _extended_clock(grids, end):
    """Search farther only if alternating portions corroborate one shared clock."""
    lags = range(-_EXTENDED_SEARCH, _EXTENDED_SEARCH + 1, _STEP)
    step = max(_STEP, ceil(end * len(grids) / 30_000))
    regions = [(end * i // 6, end * (i + 1) // 6) for i in range(6)]
    scores = [{lag: _score(grids, start, stop, lag, step) for lag in lags} for start, stop in regions]
    partitions = (scores[::2], scores[1::2])
    peaks = []
    for partition in partitions:
        combined = []
        for lag in lags:
            counts = [sum(window[lag][key] for window in partition) for key in ("same_vowel", "both_active", "either_active")]
            combined.append(_clock_score(lag, *counts))
        best, margin = _distinct_peak(combined)
        if abs(best["offset_frames"]) == _EXTENDED_SEARCH or margin < .02:
            raise _WeakCueClock("An extended clock does not have a distinct interior peak in both portions.")
        peaks.append({"peak": best, "distant_peak_margin": margin})
    offset, validation_offset = (row["peak"]["offset_frames"] for row in peaks)
    if abs(offset - validation_offset) > 6:
        raise _WeakCueClock("The two portions disagree on the extended lip clock.")
    if any(sum(_has_window_support(window[offset]) for window in partition) < 2 for partition in partitions):
        raise _WeakCueClock("The extended clock needs supported vowels in two regions of each portion.")
    windows = []
    for region, window in zip(regions, scores):
        best, margin = _distinct_peak(window.values())
        selected = window[offset]
        if (abs(best["offset_frames"] - offset) > 12 and margin >= .02 and _has_window_support(best)
                and best["same_per_either"] - selected["same_per_either"] > .04):
            raise _WeakCueClock("One section favors another clock. Check for a different edit or vocal assignment.")
        windows.append({"source_frames": list(region), "best": best, "zero": window[0], "selected": selected})
    return offset, {"method": "cue-domain-extended", "sample_every_frames": step, "windows": windows,
                    "search_max_frames": _EXTENDED_SEARCH, "portions": peaks, "validation_offset_frames": validation_offset}


def _match(source, stock, lag, member, slot):
    # A source cue or stock clip can only contribute once to a given actor.
    candidates = []
    starts = [cue.start for cue in stock]
    longest = max((cue.stop - cue.start for cue in stock), default=0.)
    for i, cue in enumerate(source):
        start, stop = cue.start + lag, cue.stop + lag
        first = bisect_right(starts, start - longest)
        last = bisect_left(starts, stop)
        for j in range(first, last):
            target = stock[j]
            if target.index != _POSE[cue.shape]:
                continue
            overlap = min(stop, target.stop) - max(start, target.start)
            ratio = overlap / (stop - start)
            if ratio < .5:
                continue
            iou = overlap / (max(stop, target.stop) - min(start, target.start))
            if iou >= .25:
                candidates.append((iou, ratio, -abs(target.start - start), i, j))
    used_source, used_stock, pairs = set(), set(), []
    for iou, ratio, _, i, j in sorted(candidates, reverse=True):
        if i in used_source or j in used_stock:
            continue
        used_source.add(i)
        used_stock.add(j)
        cue, target = source[i], stock[j]
        pairs.append({"shape": cue.shape, "duration_frames": cue.stop - cue.start, "weight": target.weight,
                      "member_id": member, "sifas_slot": slot, "source_lane": cue.lane,
                      "source_event": cue.event, "source_start_frames": cue.start, "target_clip": target.clip,
                      "target_start_seconds": target.start / FPS, "target_duration_seconds": (target.stop - target.start) / FPS,
                      "target_index": target.index, "source_coverage": round(ratio, 6), "overlap_iou": round(iou, 6)})
    return sorted(pairs, key=lambda cue: (cue["source_start_frames"], cue["source_event"]))


def _mark_stable_weights(pairs, source, stock, offset, validation_offset, member, slot):
    weights = {(row["source_lane"], row["source_event"]): row["weight"] for row in pairs}
    # Check around both three-frame lattice peaks. Agreement on the weight is sufficient when two clips carry it.
    for lag in range(min(offset, validation_offset) - 2, max(offset, validation_offset) + 3):
        if lag != offset:
            other = {(row["source_lane"], row["source_event"]): row["weight"]
                     for row in _match(source, stock, lag, member, slot)}
            weights = {key: value for key, value in weights.items() if other.get(key) == value}
    for row in pairs:
        row["reference_weight_stable"] = (row["source_lane"], row["source_event"]) in weights


def _cue_group(cue, other_lanes):
    if cue.lane == 1:
        return "common"
    for lane in other_lanes:
        for other in lane:
            if other.start >= cue.stop:
                break
            overlap = min(cue.stop, other.stop) - max(cue.start, other.start)
            if _POSE[other.shape] == _POSE[cue.shape] and 2 * overlap >= cue.stop - cue.start:
                return "coincident_personal"
    return "exclusive_personal"


def _member_coverage(source, member, matches):
    other_lanes = [cues for other, cues in source.items() if other != member]
    groups = {name: {"source_cues": 0, "matched_cues": 0, "stable_reference_weights": 0} for name in _CUE_GROUPS}
    lookup = {(row["source_lane"], row["source_event"]): row for row in matches}
    for cue in source[member]:
        summary = groups[_cue_group(cue, other_lanes)]
        summary["source_cues"] += 1
        row = lookup.get((cue.lane, cue.event))
        if row is not None:
            summary["matched_cues"] += 1
            summary["stable_reference_weights"] += row.get("reference_weight_stable", True)
    return groups


def compare_stock(lyrics_raw: bytes, timeline_raw: bytes, member_slots: dict[int, int], *,
                  song_id: str, offset_frames: int | None = None, lyrics_lanes: dict[int, int] | None = None,
                  repeat_joins: bool = False) -> dict:
    """Pair stock assets using source-member-ID to 1-based SIFAS Original slot mapping."""
    if not (isinstance(song_id, str) and re.fullmatch(r"[0-9]{4}", song_id)
            and isinstance(member_slots, dict) and member_slots
            and all(type(member) is int and 1 <= member <= 99 and type(slot) is int and 1 <= slot <= 12
                    for member, slot in member_slots.items()) and len(set(member_slots.values())) == len(member_slots)
            and (offset_frames is None or type(offset_frames) is int)):
        raise ValueError("Provide a four-digit SIFAC song ID, a unique member-to-slot mapping, and an optional integer offset.")
    own_lanes = {member: performer_lanes(member)[1] for member in member_slots}
    member_lanes = own_lanes if lyrics_lanes is None else lyrics_lanes
    if (not isinstance(member_lanes, dict) or member_lanes.keys() != member_slots.keys()
            or any(type(lane) is not int or not 2 <= lane <= 100 for lane in member_lanes.values())
            or len(set(member_lanes.values())) != len(member_lanes)):
        raise ValueError("Provide a unique personal lyrics lane for each selected SIFAC member.")
    source = _source_tracks(lyrics_raw, member_lanes)
    stock, duration = _stock_tracks(timeline_raw, member_slots)
    source_end = max((c.stop for cues in source.values() for c in cues), default=0)
    stock_end = ceil(max((c.stop for cues in stock.values() for c in cues), default=0))
    if not source_end or not stock_end:
        raise ValueError("Both stock inputs must contain selected lip cues.")
    grids = _grids(source, stock, source_end, stock_end)
    try:
        offset, clock = _clock(grids, source_end, offset_frames)
    except _WeakCueClock as short_error:
        try:
            offset, clock = _extended_clock(grids, source_end)
        except _WeakCueClock as extended_error:
            raise ValueError(f"{short_error} {extended_error} Supply an independently measured offset if available.") from extended_error
    pairs, coverage = [], {}
    for member, slot in sorted(member_slots.items()):
        matches = _match(source[member], stock[member], offset, member, slot)
        if "validation_offset_frames" in clock:
            _mark_stable_weights(matches, source[member], stock[member], offset, clock["validation_offset_frames"], member, slot)
        pairs.extend(matches)
        coverage[member] = {"sifas_slot": slot, **_member_coverage(source, member, matches)}
    if not pairs:
        raise ValueError("No same-vowel stock clips met the overlap criteria.")
    result = {"song_id": song_id, "pairs": pairs, "source_sha256": sha256(lyrics_raw).hexdigest(),
            "stock_sha256": sha256(timeline_raw).hexdigest(), "member_slots": member_slots, "lyrics_lanes": member_lanes,
            "offset_frames": offset, "alignment": clock, "source_end_seconds": source_end / FPS,
            "stock_timeline_seconds": duration, "source_cues": sum(map(len, source.values())), "member_coverage": coverage,
            "caveats": ["Cue-domain scores do not measure waveform alignment.",
                        "Pairs require the same vowel, 50 percent source coverage and temporal IoU of at least .25.",
                        "Stock weights are authored clip values before native timing, blending, and per-head scaling.",
                        "Multiple performers may share the same original common source cue.",
                        "Personal coincidences share a vowel and at least half the cue's time with another selected source actor."]}
    if repeat_joins:
        from sifac_lip_repeats import read_stock_repeat_joins

        result["stock_repeat_joins"] = read_stock_repeat_joins(timeline_raw, source, stock, pairs, offset)
    return result
