#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
sifac_camera — SIFAC camera -> portable SIFAS-space camera track
===========================================================================

Body motion has ``sifac_anim_retarget.py`` (SIFAC dance -> SIFAS ``.anim``).
This is the camera sibling: it turns a SIFAC ``.bscam`` (the ``BSCM`` camera the
extractor pulls out of a live) or the toolkit's binary camera FBX into a **dense camera track** —
position, rotation (quaternion) and field-of-view at a fixed frame rate, in
SIFAS / Unity **Y-up** space — written as a small, well-defined JSON file.

Why a track and not just the FBX?
---------------------------------
``sifac_convert.py`` already writes an *animated camera FBX* for DCC tools.  But
in SIFAS the camera does **not** live as a standalone asset — it is a set of
keyframes **inside the live timeline** (``LiveTimelineData``).  So to bring a
SIFAC camera into SIFAS you need the camera as **plain keyframe values** you can
drop onto the timeline's camera keys, not as an FBX node.  This tool produces
exactly those values:

    .bscam  --(parse: sifac_bmarc)-->  CameraAnim (sparse keys + base)
            --(sample + Y-up)------->  dense per-frame [pos, rot, fov]
            --(write)--------------->  camera.json   (ready to inject)

The **injection** step (writing these values onto a real SIFAS timeline's camera
keys) needs the exact ``LiveTimelineData`` camera-key field layout, which is
pinned from a real timeline asset the same way the mouth workflow pins it from a
UABEA dump — see the notes at the bottom of this file and the SIFAS-MODDING
``live_timeline`` tools.  This module deliberately stops at the verifiable,
engine-neutral camera track so its output is correct regardless of that step.

Usage
-----
::

    python3 sifac_camera.py --in cam_0510.bscam --out 0510_camera.json
    python3 sifac_camera.py --in cam_0510.fbx --out 0510_camera.json --fps 30
    python3 sifac_camera.py --batch ./cams --outdir ./camera_json --fps 60
"""

from __future__ import annotations

import argparse
import json
import math
import sys
from bisect import bisect_right
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))


# --------------------------------------------------------------------------- #
# Sampling helpers (work on plain (frame, value) key lists)
# --------------------------------------------------------------------------- #

def _lerp(a, b, t):
    return a + (b - a) * t


def _sample_scalar(keys, frame, base, holds=()):
    """Linear-interpolate a sparse [(idx, value)] list at integer ``frame``.

    Holds outgoing values before marked cuts and returns ``base`` if empty.
    """
    if not keys:
        return base
    if frame <= keys[0][0]:
        return keys[0][1]
    if frame >= keys[-1][0]:
        return keys[-1][1]
    for i in range(len(keys) - 1):
        f0, v0 = keys[i]
        f1, v1 = keys[i + 1]
        if f0 <= frame <= f1:
            t = 0.0 if f1 == f0 or (frame < f1 and f0 in holds) else (frame - f0) / (f1 - f0)
            return _lerp(v0, v1, t)
    return keys[-1][1]


def _sample_vec3(keys, frame, base, holds=()):
    if not keys:
        return [base[0], base[1], base[2]]
    if frame <= keys[0][0]:
        return list(keys[0][1])
    if frame >= keys[-1][0]:
        return list(keys[-1][1])
    for i in range(len(keys) - 1):
        f0, v0 = keys[i]
        f1, v1 = keys[i + 1]
        if f0 <= frame <= f1:
            t = 0.0 if f1 == f0 or (frame < f1 and f0 in holds) else (frame - f0) / (f1 - f0)
            return [_lerp(v0[c], v1[c], t) for c in range(3)]
    return list(keys[-1][1])


def _norm_quat(q):
    n = math.sqrt(q[0] * q[0] + q[1] * q[1] + q[2] * q[2] + q[3] * q[3]) or 1.0
    return (q[0] / n, q[1] / n, q[2] / n, q[3] / n)


def _nlerp_quat(a, b, t):
    """Normalised lerp with hemisphere correction — smooth, cheap, no flips."""
    d = a[0] * b[0] + a[1] * b[1] + a[2] * b[2] + a[3] * b[3]
    if d < 0.0:
        b = (-b[0], -b[1], -b[2], -b[3])
    q = (_lerp(a[0], b[0], t), _lerp(a[1], b[1], t),
         _lerp(a[2], b[2], t), _lerp(a[3], b[3], t))
    return _norm_quat(q)


def _sample_quat(keys, frame, base, holds=()):
    if not keys:
        return list(_norm_quat(base))
    if frame <= keys[0][0]:
        return list(_norm_quat(keys[0][1]))
    if frame >= keys[-1][0]:
        return list(_norm_quat(keys[-1][1]))
    for i in range(len(keys) - 1):
        f0, v0 = keys[i]
        f1, v1 = keys[i + 1]
        if f0 <= frame <= f1:
            t = 0.0 if f1 == f0 or (frame < f1 and f0 in holds) else (frame - f0) / (f1 - f0)
            return list(_nlerp_quat(v0, v1, t))
    return list(_norm_quat(keys[-1][1]))


# --------------------------------------------------------------------------- #
# CameraAnim -> dense track
# --------------------------------------------------------------------------- #

def _as_tuple3(v):
    return (float(v.x), float(v.y), float(v.z))


def _as_tuple4(q):
    return (float(q.x), float(q.y), float(q.z), float(q.w))


def camera_to_track(cam, fps=None, scale=1.0):
    """Turn a :class:`CameraAnim` into a dense per-frame camera track dict.

    Output is in SIFAS / Unity **Y-up** space (the ``.bscam`` already stands
    upright there, the same as ``sifac_convert``'s default ``--up-axis y``):

        {"format": "sifac-camera/1", "name", "fps", "frame_count", "up_axis",
         "frames": [{"t", "pos":[x,y,z], "rot":[x,y,z,w], "fov"}, ...]}
    """
    out_fps = float(fps or cam.fps or 60.0)
    end = int(cam.end_frame)
    tran = [(int(i), _as_tuple3(v)) for i, v in cam.translation]
    rot = [(int(i), _as_tuple4(q)) for i, q in cam.rotation]
    fov = [(int(i), float(f)) for i, f in cam.fov]
    base_pos = _as_tuple3(cam.base_pos)
    base_rot = _as_tuple4(cam.base_rot)
    base_fov = float(cam.base_fov)
    tran_holds = getattr(cam, "translation_holds", ())
    rot_holds = getattr(cam, "rotation_holds", ())
    fov_holds = getattr(cam, "fov_holds", ())

    frames = []
    for f in range(end + 1):
        p = _sample_vec3(tran, f, base_pos, tran_holds)
        frames.append({
            "t": round(f / out_fps, 6),
            "pos": [round(p[0] * scale, 6), round(p[1] * scale, 6), round(p[2] * scale, 6)],
            "rot": [round(c, 6) for c in _sample_quat(rot, f, base_rot, rot_holds)],
            "fov": round(_sample_scalar(fov, f, base_fov, fov_holds), 4),
        })
    return {
        "format": "sifac-camera/1",
        "name": cam.name,
        "fps": out_fps,
        "frame_count": end + 1,
        "up_axis": "y",
        "frames": frames,
    }


_FBX_INPUT_LIMIT = 16 * 1024 * 1024
_FBX_FRAME_LIMIT = 250_000
_FBX_BASIS = {"y": (1, 1, 2, 1, 0, 1), "z": (2, 1, 1, -1, 0, 1)}


def _fbx_properties(node):
    props = node.find("Properties70")
    return {row.props[0]: row.props[4:] for row in props.find_all("P") if len(row.props) >= 5} if props else {}


def _fbx_curve(curve):
    nodes = [curve.find(name) for name in ("KeyTime", "KeyValueFloat", "KeyAttrFlags", "KeyAttrRefCount")]
    if any(node is None or len(node.props) != 1 or not isinstance(node.props[0], list) for node in nodes):
        raise ValueError("FBX camera curve fields are incomplete")
    times, values, flags, counts = (node.props[0] for node in nodes)
    if (not times or len(times) != len(values) or len(flags) != len(counts) or not flags
            or not all(isinstance(i, int) for i in times + flags + counts)
            or any(a >= b for a, b in zip(times, times[1:]))
            or any(not math.isfinite(v) for v in values)
            or any((flag & 0xE) not in (2, 4) or ((flag & 0xE) == 2 and (flag & 0x100)) for flag in flags)
            or any(count <= 0 for count in counts) or sum(counts) != len(times)):
        raise ValueError("FBX camera needs finite ordered linear or previous-value constant keys")
    holds = set()
    start = 0
    for flag, count in zip(flags, counts):
        if (flag & 0xE) == 2:
            holds.update(times[start:start + count])
        start += count
    return times, values, holds


def _fbx_sample(curve, time, default, interpolate=_lerp):
    if curve is None:
        return default
    times, values, holds = curve
    i = bisect_right(times, time)
    if i == 0:
        return values[0]
    if i == len(times) or times[i - 1] in holds:
        return values[i - 1]
    return interpolate(values[i - 1], values[i], (time - times[i - 1]) / (times[i] - times[i - 1]))


def _fbx_camera_track(path, fps=None, scale=1.0):
    """Recover the camera take written by sifac_convert in Unity Y-up space."""
    from sifac_fbx import KTIME_SECOND
    from sifac_fbx_encode import parse_fbx
    from sifac_mathutil import Vec3, euler_xyz_to_mat3, mat3_row_to_quat

    with Path(path).open("rb") as stream:
        data = stream.read(_FBX_INPUT_LIMIT + 1)
    if len(data) > _FBX_INPUT_LIMIT:
        raise ValueError("FBX exceeds the camera reader size limit")
    roots = {node.name: node for node in parse_fbx(data, max_array_bytes=_FBX_INPUT_LIMIT)}
    creator = roots.get("Creator")
    file_id = roots.get("FileId")
    if (creator is None or creator.props != ["sifac_convert"] or file_id is None
            or file_id.props != [b"sifac-converter-"]):
        raise ValueError("Use a binary camera FBX exported by sifac_convert")

    global_settings = roots.get("GlobalSettings")
    if global_settings is None:
        raise ValueError("FBX camera global settings are missing")
    settings = _fbx_properties(global_settings)
    axes = ("UpAxis", "UpAxisSign", "FrontAxis", "FrontAxisSign", "CoordAxis", "CoordAxisSign")
    basis = tuple(settings.get(axis, [None])[0] for axis in axes)
    if (basis not in _FBX_BASIS.values() or settings.get("TimeMode") != [14]
            or settings.get("UnitScaleFactor") != [100]):
        raise ValueError("Unsupported FBX camera axes, units or timing")
    z_up = basis == _FBX_BASIS["z"]
    source_fps = settings.get("CustomFrameRate", [0])[0]
    out_fps = float(source_fps if fps is None else fps)
    if not math.isfinite(out_fps) or not 0 < out_fps <= 1000 or not math.isfinite(scale):
        raise ValueError("Camera FPS must be in (0, 1000] and scale must be finite")

    objects, links = roots.get("Objects"), roots.get("Connections")
    if objects is None or links is None:
        raise ValueError("FBX camera objects or connections are missing")
    models = [node for node in objects.find_all("Model") if node.props[2:] == ["Camera"]]
    attrs = [node for node in objects.find_all("NodeAttribute") if node.props[2:] == ["Camera"]]
    stacks = objects.find_all("AnimationStack")
    layers = objects.find_all("AnimationLayer")
    if not (len(models) == len(attrs) == len(stacks) == len(layers) == 1):
        raise ValueError("Expected one camera, attribute, take and animation layer in the FBX")
    model, attr, stack, layer = (rows[0] for rows in (models, attrs, stacks, layers))
    if any(not node.props or not isinstance(node.props[0], int) for node in (model, attr, stack, layer)):
        raise ValueError("Invalid FBX camera object ID")
    model_id, attr_id, stack_id, layer_id = (node.props[0] for node in (model, attr, stack, layer))
    edges = [node.props for node in links.find_all("C")]
    if (["OO", attr_id, model_id] not in edges or ["OO", layer_id, stack_id] not in edges
            or [edge[2] for edge in edges if edge[:2] == ["OO", model_id] and len(edge) == 3] != [0]):
        raise ValueError("Unsupported FBX camera hierarchy")

    model_props = _fbx_properties(model)
    attr_props = _fbx_properties(attr)
    zero_props = ("PreRotation", "PostRotation", "RotationPivot", "RotationOffset", "ScalingPivot",
                  "ScalingOffset", "GeometricTranslation", "GeometricRotation", "RotationOrder")
    if (model_props.get("Lcl Scaling") != [1, 1, 1]
            or model_props.get("GeometricScaling", [1, 1, 1]) != [1, 1, 1]
            or any(any(model_props.get(prop, [])) for prop in zero_props)
            or attr_props.get("CameraProjectionType", [0]) != [0]):
        raise ValueError("Unsupported FBX camera transform or projection")

    base = {}
    for owner, prop, axes in ((model_props, "Lcl Translation", "XYZ"), (model_props, "Lcl Rotation", "XYZ"),
                               (attr_props, "FieldOfView", "X")):
        values = owner.get(prop, [])
        if len(values) != len(axes) or not all(isinstance(v, (int, float)) and math.isfinite(v) for v in values):
            raise ValueError(f"Invalid FBX camera {prop} defaults")
        base.update({(prop, axis): v for axis, v in zip(axes, values)})

    nodes = {node.props[0] for node in objects.find_all("AnimationCurveNode") if node.props}
    curves = {node.props[0]: node for node in objects.find_all("AnimationCurve") if node.props}
    targets = {}
    for edge in edges:
        if len(edge) != 4 or edge[0] != "OP" or edge[2] not in (model_id, attr_id):
            continue
        _, node, target, prop = edge
        choices = ("Lcl Translation", "Lcl Rotation") if target == model_id else ("FieldOfView",)
        if node not in nodes or node in targets or prop not in choices or prop in targets.values():
            raise ValueError("Unsupported or ambiguous FBX camera channel")
        # Earlier sifac_convert files left the FOV curve node unattached to the
        # take layer. Its OP binding to the only camera attribute is sufficient.
        if prop != "FieldOfView" and ["OO", node, layer_id] not in edges:
            raise ValueError("FBX camera transform curve has no animation layer")
        targets[node] = prop

    channels = {}
    for edge in edges:
        if len(edge) != 4 or edge[0] != "OP" or edge[2] not in targets:
            continue
        _, curve_id, node, axis = edge
        prop = targets[node]
        axis = axis[2:] if isinstance(axis, str) and axis.startswith("d|") else axis
        channel = prop, "X" if prop == "FieldOfView" and axis == "FieldOfView" else axis
        if channel not in base or channel in channels or curve_id not in curves:
            raise ValueError("Unsupported or ambiguous FBX camera curve")
        channels[channel] = _fbx_curve(curves[curve_id])

    take = _fbx_properties(stack)
    start, stop = take.get("LocalStart", [None])[0], take.get("LocalStop", [None])[0]
    if (not isinstance(start, int) or not isinstance(stop, int) or stop < start
            or any(times[0] < start or times[-1] > stop for times, _, _ in channels.values())):
        raise ValueError("Invalid FBX camera take range")
    duration_ticks = stop - start
    raw_frames = duration_ticks * out_fps / KTIME_SECOND
    nearest = round(raw_frames)
    last_frame = nearest if abs(raw_frames - nearest) < 1e-7 else math.ceil(raw_frames)
    if duration_ticks:
        last_frame = max(1, last_frame)
        preceding_ticks = round((last_frame - 1) * KTIME_SECOND / out_fps)
        if round(preceding_ticks / KTIME_SECOND, 6) >= round(duration_ticks / KTIME_SECOND, 6):
            # Keep the authored endpoint when both samples have the same JSON time.
            last_frame -= 1
    if last_frame >= _FBX_FRAME_LIMIT:
        raise ValueError("FBX camera track exceeds the sample limit")
    fov_channel = ("FieldOfView", "X")
    fov_values = channels[fov_channel][1] if fov_channel in channels else [base[fov_channel]]
    if any(not 0 < value < 180 for value in fov_values):
        raise ValueError("FBX camera FOV is invalid. Try converting the original .bscam.")

    def sample(prop, axis, time):
        key = prop, axis
        return _fbx_sample(channels.get(key), time, base[key])

    def quaternion(degrees):
        matrix = euler_xyz_to_mat3(Vec3(*map(math.radians, degrees)))
        if z_up:
            matrix = [[row[0], row[2], -row[1]] for row in matrix]
        return _as_tuple4(mat3_row_to_quat(matrix))

    rotation_lanes = [channels.get(("Lcl Rotation", axis)) for axis in "XYZ"]
    base_rot = quaternion([base["Lcl Rotation", axis] for axis in "XYZ"])
    rotation = None
    if any(lane is not None for lane in rotation_lanes):
        x, y, z = rotation_lanes
        if (x is None or y is None or z is None or x[0] != y[0] or x[0] != z[0]
                or x[2] != y[2] or x[2] != z[2]):
            raise ValueError("FBX camera rotation needs synchronized XYZ keys and interpolation")
        # The toolkit stores BSCM quaternion keys as Euler triples. Rebuild
        # each quaternion before resampling to avoid flips at Euler singularities.
        rotation = x[0], [quaternion(angles) for angles in zip(x[1], y[1], z[1])], x[2]

    frames = []
    previous_rot = None
    for f in range(last_frame + 1):
        elapsed = duration_ticks if f == last_frame else round(f * KTIME_SECOND / out_fps)
        time = start + elapsed
        pos = [sample("Lcl Translation", axis, time) for axis in "XYZ"]
        if z_up:
            pos = [pos[0], pos[2], -pos[1]]
        rot = _fbx_sample(rotation, time, base_rot, _nlerp_quat)
        if previous_rot is not None and sum(a * b for a, b in zip(previous_rot, rot)) < 0:
            rot = tuple(-value for value in rot)
        previous_rot = rot
        frames.append({"t": round(elapsed / KTIME_SECOND, 6),
                       "pos": [round(value * scale, 6) for value in pos],
                       "rot": [round(value, 6) for value in rot],
                       "fov": round(sample(*fov_channel, time), 4)})
    return {"format": "sifac-camera/1", "name": Path(path).stem, "fps": out_fps,
            "frame_count": len(frames), "up_axis": "y", "frames": frames}


def convert_file(bscam_path, out_json, fps=None, scale=1.0, verbose=True):
    """Convert a BSCM file or toolkit camera FBX to the camera JSON format."""
    path, output = Path(bscam_path), Path(out_json)
    if path.resolve() == output.resolve() or (output.exists() and path.samefile(output)):
        raise ValueError("Camera input and JSON output must be different files")
    if path.suffix.lower() == ".fbx":
        track = _fbx_camera_track(path, fps=fps, scale=scale)
    else:
        import sifac_bmarc
        parsed = sifac_bmarc.parse_bscam(path.read_bytes(), path.stem)
        if parsed.camera is None:
            raise ValueError("no camera data in %s" % path)
        track = camera_to_track(parsed.camera, fps=fps, scale=scale)

    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(track, indent=1), encoding="utf-8")
    if verbose:
        print("[ok] %s  (%d frames @ %g fps, fov %.1f..%.1f)"
              % (out_json, track["frame_count"], track["fps"],
                 min(f["fov"] for f in track["frames"]),
                 max(f["fov"] for f in track["frames"])))
    return out_json


# --------------------------------------------------------------------------- #
# CLI
# --------------------------------------------------------------------------- #

def main(argv=None):
    ap = argparse.ArgumentParser(
        description="Convert a SIFAC .bscam or toolkit camera FBX into a portable "
                    "Y-up camera track (JSON).")
    ap.add_argument("--in", dest="inp", help="source .bscam or toolkit camera .fbx")
    ap.add_argument("--out", help="output .json path")
    ap.add_argument("--batch", help="folder of .bscam files")
    ap.add_argument("--outdir", help="output folder for --batch")
    ap.add_argument("--fps", type=float, default=None, help="BSCM playback rate or FBX sample rate (default: declared fps)")
    ap.add_argument("--scale", type=float, default=1.0, help="position scale")
    args = ap.parse_args(argv)

    if args.batch:
        base = Path(args.batch)
        outdir = Path(args.outdir or "camera_json")
        files = sorted(p for p in base.rglob("*") if p.suffix.lower() == ".bscam")
        if not files:
            print("no .bscam files under", base)
            return 1
        for fb in files:
            out = outdir / (fb.stem + ".json")
            try:
                convert_file(fb, out, fps=args.fps, scale=args.scale)
            except Exception as exc:  # keep going through the batch
                print("[fail] %s: %s" % (fb.name, exc))
        return 0

    if not args.inp or not args.out:
        ap.error("--in and --out are required (or use --batch/--outdir)")
    convert_file(args.inp, args.out, fps=args.fps, scale=args.scale)
    return 0


# --------------------------------------------------------------------------- #
# Injecting into a SIFAS live timeline (notes)
# --------------------------------------------------------------------------- #
#
# In SIFAS the camera is a set of keyframes inside the live timeline
# (LiveTimelineData), not a standalone asset.  To inject this track you overwrite
# the timeline's camera keys with these per-frame pos / rot / fov values, the
# same way the SIFAS-MODDING live_timeline/ tools overwrite the mouth keys from a
# UABEA dump (and the same template-replacement idea as sifac_anim_to_bundle.py):
#
#   1. Dump the target timeline (UABEA text or UnityPy typetree) and locate its
#      camera key list (position / lookAt-or-rotation / fov over time).
#   2. Resample THIS track onto the timeline's key times (it is already dense,
#      so this is a lookup) and write the values back.
#   3. Repack the bundle and install it with elichika's live_dance_installer.py.
#
# The exact camera-key field names differ per timeline build, so that step is
# pinned from a real sample rather than guessed here — keeping this converter's
# output (the camera track itself) correct on its own.

if __name__ == "__main__":
    sys.exit(main())
