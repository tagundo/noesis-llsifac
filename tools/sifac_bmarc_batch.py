"""Resolve extracted SIFAC performer motion and bind models before batch retargeting."""

from collections import defaultdict
from fractions import Fraction
from functools import cache
from hashlib import sha256
import json
from math import ceil, isfinite
from pathlib import Path
import re
from struct import error as StructError
from unicodedata import normalize
from zlib import error as ZlibError

from sifac_bmarc import parse_bmarc
from sifac_scene import canonical_bone_name


_CAST = r"[0-9]{2}_[a-z][a-z0-9]*"
_MODEL = re.compile(rf"mod_({_CAST})(?:_.+)?\Z")
_MOTION = re.compile(rf"mot_({_CAST})_.+\Z")
_SONG = re.compile(rf"mot_{_CAST}_([0-9]{{4}})_.+\Z")
_PATH_OPTIONS = ("source_rest", "prefab", "skeleton", "bundle_template", "target_model")
_PROFILE_OPTIONS = (*_PATH_OPTIONS, "member", "bundle_target")
_ARTICULATION = {"Hips", "Spine", "Head", "LeftHand", "RightHand", "LeftFoot", "RightFoot"}
_INPUT_ERRORS = (OSError, ValueError, KeyError, IndexError, StructError, ZlibError)


def _unique_object(items):
    result = dict(items)
    if len(items) != len(result):
        raise ValueError("The character profile JSON contains a duplicate key.")
    return result


def _profiles(path):
    if path is None:
        return {}
    path = Path(path).expanduser().resolve()
    data = json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=_unique_object)
    if not isinstance(data, dict):
        raise ValueError("Character profiles must be an object keyed by SIFAC cast, such as 01_honoka.")
    profiles = {}
    for cast, profile in data.items():
        if (not re.fullmatch(_CAST, cast) or not isinstance(profile, dict)
                or set(profile) - set(_PROFILE_OPTIONS)
                or any(not isinstance(value, str) or not value.strip() for value in profile.values())):
            raise ValueError(f"Invalid character profile: {cast}")
        profiles[cast] = {key: str((path.parent / Path(value).expanduser()).resolve()) if key in _PATH_OPTIONS else value
                          for key, value in profile.items()}
    return profiles


def _song_clocks(path):
    if path is None:
        return None
    data = json.loads(Path(path).read_text(encoding="utf-8"), object_pairs_hook=_unique_object)
    if not isinstance(data, dict) or not data:
        raise ValueError("Song clocks must be keyed by four-digit SIFAC song IDs.")
    for song, span in data.items():
        if not (re.fullmatch(r"[0-9]{4}", song) and isinstance(span, dict)
                and type(span.get("start")) is int and span["start"] >= 0):
            raise ValueError(f"Choose an aligned raw start frame for SIFAC song {song}.")
        if set(span) == {"start", "end"} and type(span["end"]) is int and span["end"] > span["start"]:
            continue
        if set(span) == {"start", "audio_samples", "audio_rate"} and _valid_audio_counts(
            span["audio_samples"], span["audio_rate"]
        ):
            continue
        raise ValueError(f"Choose an inclusive raw end frame or exact audio sample count and rate for song {song}.")
    return data


def _valid_audio_counts(samples, rate):
    return type(samples) is int and samples > 0 and type(rate) is int and rate > 0


def audio_source_end(start, samples, rate, fps):
    """Return the inclusive authored frame covering the last instant of the audio."""
    if type(start) is not int or start < 0 or not _valid_audio_counts(samples, rate):
        raise ValueError("Set a non-negative source start and positive integer audio sample count and rate.")
    if not isfinite(fps) or fps <= 0:
        raise ValueError("The authored take has an invalid frame rate.")
    return start + ceil(Fraction(samples, rate) * Fraction(str(fps)))


def _bmarc_files(root):
    return sorted(path for path in root.rglob("*") if path.suffix.casefold() == ".bmarc" and path.is_file())


def _key(pattern, name):
    match = pattern.fullmatch(name.casefold())
    return match[1] if match else None


def _rig_names(names):
    unique = {canonical_bone_name(name) for name in names}
    if len(unique) != len(names):
        raise ValueError("The source model has duplicate bone names.")
    return unique


def check_motion_binding(bones, tracks, *, take_name, model_name, drop_unbound=False):
    """Check canonical bone and track names against the original performer bind.

    Refuses a take and model of different casts and a model without the articulation bones, always. An authored track
    whose bone the bind lacks is refused too, unless drop_unbound (the retarget's --drop-unbound-tracks): then the
    sorted names of those tracks are returned for the caller to skip and report. Returns [] when every track binds."""
    performer = _key(_MOTION, take_name)
    model_cast = _key(_MODEL, model_name)
    if performer and model_cast and performer != model_cast:
        raise ValueError("The authored take and original model do not identify the same SIFAC cast.")
    if not _ARTICULATION <= bones:
        raise ValueError("The source model has an incomplete performer bind skeleton.")
    missing = sorted(set(tracks) - set(bones))
    if missing and not drop_unbound:
        raise ValueError("The source bind does not contain authored tracks: " + ", ".join(missing))
    return missing


def _take(motion, archive, cast, chosen):
    clips = [clip for clip in archive.animations if chosen is None or clip.name == chosen]
    if len(clips) != 1:
        names = ", ".join(clip.name for clip in archive.animations) or "none"
        raise ValueError(f"Choose an exact take for {motion.name} with --take. Available: {names}")
    clip = clips[0]
    if _key(_MOTION, clip.name) != cast:
        raise ValueError("The motion file and authored take do not identify the same SIFAC cast.")
    if not isfinite(clip.fps) or clip.fps <= 0 or clip.end_frame <= 0:
        raise ValueError("The authored take has an invalid frame rate or duration.")
    tracks = [canonical_bone_name(track.bone_name) for track in clip.tracks
              if track.translation or track.rotation or track.scale]
    if not tracks or len(set(tracks)) != len(tracks):
        raise ValueError("The authored take has no active bone tracks or repeats a bone name.")
    return clip, set(tracks)


def _read_motion(motion, cast, chosen):
    raw = motion.read_bytes()
    archive = parse_bmarc(raw, motion.stem)
    clip, tracks = _take(motion, archive, cast, chosen)
    identity = {"take": clip.name, "motion_sha256": sha256(raw).hexdigest(), "fps": clip.fps,
                "end_frame": clip.end_frame}
    embedded = [bone.name for bone in archive.model.bones] if archive.model is not None else []
    return identity, tracks, embedded


def _output_key(path):
    return normalize("NFC", str(Path(path).resolve())).casefold()


def plan_batch(motion_dir, models_dir, outdir, *, profile_file, take, defaults, formats, resolve_formats,
               song_clock_file=None):
    """Return deterministic jobs and explain entries that cannot be safely paired."""
    motion_dir, models_dir, outdir = (Path(path).expanduser().resolve() for path in (motion_dir, models_dir, outdir))
    if not motion_dir.is_dir() or not models_dir.is_dir():
        raise ValueError("Choose existing motion and original model directories.")
    profiles = _profiles(profile_file)
    clocks = _song_clocks(song_clock_file)
    models = defaultdict(list)
    for path in _bmarc_files(models_dir):
        if cast := _key(_MODEL, path.stem):
            models[cast].append(path)

    @cache
    def digest(path):
        return sha256(path.read_bytes()).hexdigest()

    @cache
    def rig(path):
        model = parse_bmarc(path.read_bytes(), path.stem).model
        return _rig_names([bone.name for bone in model.bones] if model is not None else [])

    jobs, destinations = [], defaultdict(list)
    for motion in _bmarc_files(motion_dir):
        if not motion.stem.casefold().startswith("mot_"):
            continue
        cast = _key(_MOTION, motion.stem)
        job = {"motion": str(motion), "cast": cast, "status": "needs_review"}
        jobs.append(job)
        try:
            if cast is None:
                raise ValueError("The motion filename does not declare an exact SIFAC cast key.")
            options = {**defaults, **profiles.get(cast, {})}
            identity, tracks, embedded = _read_motion(motion, cast, take)
            job.update(identity)
            if clocks is not None:
                song = _key(_SONG, motion.stem)
                if song is None or song != _key(_SONG, identity["take"]) or song not in clocks:
                    raise ValueError("Choose an aligned frame range for the exact authored song ID.")
                span = clocks[song]
                start = span["start"]
                if "end" in span:
                    end = span["end"]
                else:
                    end = audio_source_end(start, span["audio_samples"], span["audio_rate"], identity["fps"])
                if end > identity["end_frame"]:
                    raise ValueError(f"The authored take does not cover the range for song {song}.")
                job.update(song_id=song, source_start=start, source_end=end)
                if "audio_samples" in span:
                    job.update(audio_samples=span["audio_samples"], audio_rate=span["audio_rate"],
                               audio_duration=span["audio_samples"] / span["audio_rate"])
            rest = None
            if override := options.get("source_rest"):
                rest = Path(override)
                if rest.suffix.casefold() != ".bmarc" or _key(_MODEL, rest.stem) != cast:
                    raise ValueError(f"The selected source_rest must be a model BMARC for {cast}.")
            elif not embedded:
                candidates = models[cast]
                job["model_candidates"] = [str(path) for path in candidates]
                exact = [path for path in candidates if path.stem.casefold() == f"mod_{cast}"]
                if not exact:
                    raise ValueError(f"No original mod_{cast}.bmarc. Select its exact model with source_rest in the profile.")
                if len({digest(path) for path in exact}) != 1:
                    raise ValueError(f"Ambiguous original mod_{cast}.bmarc models. Select source_rest in the profile.")
                rest = exact[0]
            names = _rig_names(embedded) if rest is None else rig(rest)
            check_motion_binding(names, tracks, take_name=identity["take"], model_name=rest.stem if rest else "")
            for key in _PATH_OPTIONS[1:]:
                if value := options.get(key):
                    path = Path(value).expanduser().resolve()
                    if not path.is_file():
                        raise ValueError(f"The selected {key} file does not exist: {path}")
                    options[key] = str(path)
            options["source_rest"] = str(rest) if rest else None
            output_formats = resolve_formats(formats, options.get("bundle_template"), options.get("bundle_target"))
            out = outdir / motion.relative_to(motion_dir).with_suffix(".anim")
            outputs = [str(out.with_suffix(".bundle" if fmt == "unity" else f".{fmt}")) for fmt in output_formats]
            job.update(status="ready", options=options, formats=output_formats, output=outputs[0], outputs=outputs,
                       rest_sha256=digest(rest) if rest else job["motion_sha256"], bound_tracks=len(tracks))
            for output in set(outputs):
                destinations[_output_key(output)].append(job)
        except _INPUT_ERRORS as exc:
            job["reason"] = str(exc)

    if not jobs:
        raise ValueError("No mot_*.bmarc files found under the motion directory.")
    templates = {_output_key(job["options"]["bundle_template"]) for job in jobs if job["status"] == "ready"
                 and job["options"].get("bundle_template")}
    for path, claimants in destinations.items():
        if len(claimants) > 1 or path in templates:
            for job in claimants:
                job.update(status="needs_review", reason=f"Output path collides with another job or input template: {path}")
    return jobs
