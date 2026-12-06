"""Fit lip weights from aligned, one-to-one pairs of official MV cues."""

import math
import re
from statistics import fmean, median


PROFILE_SCHEMA = "sifac-lip-calibration/1"
LEGACY_WEIGHT = 1.0
SHORT_FRAMES = 6
MIN_CLIPS_PER_SONG = 6
SHAPES = range(1, 8)
_TOLERANCE = 1e-9


def _song_id(value):
    return isinstance(value, str) and re.fullmatch(r"[0-9]{4}", value) is not None


def _check_shape(shape):
    if type(shape) is not int or shape not in SHAPES:
        raise ValueError("Choose an original SIFAC mouth shape from 1 to 7.")


def _check_duration(duration_frames):
    if type(duration_frames) is not int or not 0 < duration_frames <= 60 * 3600:
        raise ValueError("Choose a positive duration in original 60 Hz source frames.")


def _check_weight(weight):
    if type(weight) not in (int, float) or not 0 <= weight <= 1 or not math.isfinite(weight):
        raise ValueError("A measured lip clip weight must be finite and within 0–1.")


def reference_weight_is_stable(document, pair):
    alignment = document.get("alignment")
    extended = isinstance(alignment, dict) and alignment.get("method") == "cue-domain-extended"
    stable = pair.get("reference_weight_stable", None if extended else True)
    if type(stable) is not bool:
        raise ValueError("An extended lip comparison needs a boolean stability result for every measured weight.")
    return stable


def _candidate(song_rows, *, split):
    # Fit a median of song medians so a long track cannot drown out a short one.
    bins = [{song: [weight for duration, weight in rows if not split or (duration <= SHORT_FRAMES) == short]
             for song, rows in song_rows.items()} for short in ((True, False) if split else (True,))]
    if any(len(weights) < MIN_CLIPS_PER_SONG for group in bins for weights in group.values()):
        return None
    centers = [{song: median(weights) for song, weights in group.items()} for group in bins]
    folds = []
    band_folds = [[] for _ in bins]
    for held_song in sorted(song_rows):
        errors, legacy_errors = [], []
        for group, song_centers, band in zip(bins, centers, band_folds):
            predicted = median(center for song, center in song_centers.items() if song != held_song)
            actual = group[held_song]
            band_errors = [abs(predicted - weight) for weight in actual]
            band_legacy_errors = [LEGACY_WEIGHT - weight for weight in actual]
            errors.extend(band_errors)
            legacy_errors.extend(band_legacy_errors)
            band.append({"held_out_mae": fmean(band_errors), "legacy_mae": fmean(band_legacy_errors)})
        folds.append({"song_id": held_song, "clips": len(errors), "legacy_mae": fmean(legacy_errors),
                      "held_out_mae": fmean(errors)})
    if split and not all(_improves(band, [fold["legacy_mae"] for fold in band]) for band in band_folds):
        return None
    return [median(group.values()) for group in centers], folds


def _improves(folds, reference_errors):
    differences = [fold["held_out_mae"] - reference for fold, reference in zip(folds, reference_errors)]
    return all(delta <= _TOLERANCE for delta in differences) and any(delta < -_TOLERANCE for delta in differences)


def fit_profile(song_documents):
    """Fit a versioned profile from normalized stock cue matches for distinct songs.

    Each song document contains a song_id and accepted pairs. Each pair has the
    original integer shape, the untrimmed duration_frames, and the stock
    MemberLipSyncClip weight. Match each source and stock cue at most once
    before calling this function. Shape 3 stays distinct from shape 2.
    """
    if not isinstance(song_documents, (list, tuple)):
        raise ValueError("Expected a list of song comparisons.")
    shapes = {shape: {} for shape in SHAPES}
    songs = set()
    for document in song_documents:
        if not isinstance(document, dict) or not _song_id(document.get("song_id")):
            raise ValueError("Each set of matched clips needs a four-digit SIFAC song ID.")
        song = document["song_id"]
        if song in songs:
            raise ValueError(f"Duplicate calibration song {song}.")
        pairs = document.get("pairs")
        if not isinstance(pairs, list) or not pairs:
            raise ValueError(f"Calibration song {song} has no accepted clip pairs.")
        stable_count = 0
        for pair in pairs:
            if not isinstance(pair, dict):
                raise ValueError("A matched lip clip pair must be an object.")
            shape, duration, weight = pair.get("shape"), pair.get("duration_frames"), pair.get("weight")
            _check_shape(shape)
            _check_duration(duration)
            _check_weight(weight)
            if not reference_weight_is_stable(document, pair):
                continue
            shapes[shape].setdefault(song, []).append((duration, float(weight)))
            stable_count += 1
        if not stable_count:
            raise ValueError(f"Calibration song {song} has no stock weights stable around the selected clock.")
        songs.add(song)
    if len(songs) < 2:
        raise ValueError("Lip calibration needs matches from at least two distinct songs.")

    rules, evaluations = [], []
    for shape, song_rows in shapes.items():
        evidence = {"shape": shape, "clips_by_song": {song: len(song_rows[song]) for song in sorted(song_rows)}}
        evaluations.append(evidence)
        whole = _candidate(song_rows, split=False) if len(song_rows) >= 2 else None
        if whole is None:
            evidence["selected"] = "legacy"
            continue
        weights, folds = whole
        legacy_errors = [fold["legacy_mae"] for fold in folds]
        evidence["shape_folds"] = folds
        use_whole = _improves(folds, legacy_errors)
        split = _candidate(song_rows, split=True)
        if split is not None:
            split_weights, split_folds = split
            evidence["duration_folds"] = split_folds
            reference = [fold["held_out_mae"] for fold in folds] if use_whole else legacy_errors
            if _improves(split_folds, reference):
                rules.append({"shape": shape, "short_weight": split_weights[0], "long_weight": split_weights[1]})
                evidence["selected"] = "duration"
                continue
        if use_whole:
            rules.append({"shape": shape, "weight": weights[0]})
        evidence["selected"] = "shape" if use_whole else "legacy"
    return {"schema": PROFILE_SCHEMA, "songs": sorted(songs), "rules": rules, "evaluations": evaluations}


def validate_profile(profile):
    """Return accepted rules keyed by original shape from a calibration profile."""
    if not isinstance(profile, dict) or profile.get("schema") != PROFILE_SCHEMA:
        raise ValueError("Unsupported SIFAC lip calibration profile version.")
    songs = profile.get("songs")
    if not isinstance(songs, list) or not all(_song_id(song) for song in songs) or len(set(songs)) < 2:
        raise ValueError("A lip calibration profile needs at least two distinct source songs.")
    if len(set(songs)) != len(songs):
        raise ValueError("A lip calibration profile repeats a source song.")
    rules = profile.get("rules")
    if not isinstance(rules, list) or len(rules) > len(SHAPES):
        raise ValueError("Invalid lip calibration rules.")
    indexed = {}
    for rule in rules:
        if not isinstance(rule, dict) or set(rule) not in ({"shape", "weight"},
                                                         {"shape", "short_weight", "long_weight"}):
            raise ValueError("A lip calibration rule must specify one weight or both duration weights.")
        shape = rule["shape"]
        _check_shape(shape)
        if shape in indexed:
            raise ValueError(f"The lip calibration repeats shape {shape}.")
        for key in set(rule) - {"shape"}:
            _check_weight(rule[key])
        indexed[shape] = rule
    return indexed


def apply_weight(profile, shape, duration_frames):
    """Return the calibrated weight or the original unit weight for an unsupported shape."""
    _check_shape(shape)
    _check_duration(duration_frames)
    rule = validate_profile(profile).get(shape)
    if rule is None:
        return LEGACY_WEIGHT
    if "weight" in rule:
        return float(rule["weight"])
    return float(rule["short_weight" if duration_frames <= SHORT_FRAMES else "long_weight"])
