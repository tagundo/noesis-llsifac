#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
sifac_anim_retarget — Unity-free SIFAC -> SIFAS animation retarget
==================================================================

Converts a SIFAC (PS4/Arcade) BMARC or FBX motion into a SIFAS
(School idol festival ALL STARS) ``.anim`` clip, **without going through
Unity's Humanoid retargeting**.

How it works
------------
1. Read the authored motion and the original SIFAC bind rig. A raw BMARC
   motion can use the original model BMARC directly. An animation-only FBX
   needs a separate matching rest FBX.
2. Rebuild the SIFAS skeleton at its rest pose (bundled prefab data, or a
   prefab you point at).  The skeleton is built in Blender space with the
   fixed coordinate change ``B = Rx(+90)`` (Unity Y-up -> Blender Z-up).
3. Compute SIFAS joint rotations from each authored pose, preserving limb
   directions on the target's own bone lengths. Use the bind rigs to align
   the roll axes and the target skeleton's local transform conventions.
4. Undo ``B`` to return to Unity space and express each bone as a
   *local-to-parent* rotation -- exactly what a Unity ``.anim`` stores.
   Root/stage translation comes from the SIFAC pelvis, on ``Hips_Position``.
5. Write a generic ``.anim`` (rotation curves + Hips_Position curve,
   ``ClipBindingConstant`` with CRC32 path hashes, member-relative paths,
   60 fps metadata) -- matched to real SIFAS game clips.

The rest round-trip (rig rebuilt and read back) reproduces the prefab's own
local quaternions to ~0.04 deg, and the retarget was validated by driving a
real SIFAS body mesh from the output and confirming a natural pose (no twist).

Requirements
------------
Blender's Python module (same one the FBX converter uses)::

    pip install bpy

Usage
-----
Single file::

    python3 sifac_anim_retarget.py --sifac mot_06_maki_0510.bmarc \\
        --source-rest mod_06_maki.bmarc \\
        --out 0510.anim --member ch0004_co0019_member --name "0510 Daring"

Batch a folder::

    python3 sifac_anim_retarget.py --batch ./sifac_motions --source-rest mod_06_maki.bmarc \\
        --outdir ./anim_out --member ch0004_co0019_member

It also runs inside Blender (``blender -b --python sifac_anim_retarget.py --
<args>``); the same argument list is read after a lone ``--``.
"""

from __future__ import annotations

import argparse
import json
import math
import os
import sys
import zlib
from pathlib import Path

HERE = Path(__file__).resolve().parent
DEFAULT_SKELETON = HERE / "data" / "sifas_core_skeleton.json"
# Blender's --python executes the file without adding its directory to sys.path.
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

try:
    import bpy
    import mathutils
    from mathutils import Matrix, Quaternion, Vector
    HAVE_BPY = True
except Exception:  # pragma: no cover - exercised only without bpy
    HAVE_BPY = False


# Unity Y-up (left handed) -> Blender Z-up (right handed); pure rotation, det +1.
def _B():
    return Matrix(((1, 0, 0, 0), (0, 0, -1, 0), (0, 1, 0, 0), (0, 0, 0, 1)))


# --------------------------------------------------------------------------- #
# Skeleton source: bundled JSON, or a SIFAS member .prefab
# --------------------------------------------------------------------------- #

def _parse_prefab(prefab_path):
    """Return name -> (parent_name, rot_xyzw, pos_xyz) and name -> rel_path."""
    import re
    txt = Path(prefab_path).read_text(encoding="utf-8", errors="replace")
    docs = re.split(r'^--- !u!(\d+) &(-?\d+).*$', txt, flags=re.M)
    gos, trs = {}, {}
    i = 1
    while i + 2 < len(docs):
        cls, fid, body = docs[i], docs[i + 1], docs[i + 2]
        if cls == "1":
            m = re.search(r'm_Name:\s*"?([^"\n]+?)"?\s*$', body, re.M)
            gos[fid] = m.group(1).strip() if m else "?"
        elif cls == "4":
            go = re.search(r'm_GameObject:\s*\{fileID:\s*(-?\d+)\}', body)
            rot = re.search(r'm_LocalRotation:.*?x:\s*([-\d.eE]+),\s*y:\s*([-\d.eE]+),'
                            r'\s*z:\s*([-\d.eE]+),\s*w:\s*([-\d.eE]+)', body, re.S)
            pos = re.search(r'm_LocalPosition:.*?x:\s*([-\d.eE]+),\s*y:\s*([-\d.eE]+),'
                            r'\s*z:\s*([-\d.eE]+)', body, re.S)
            fa = re.search(r'm_Father:\s*\{fileID:\s*(-?\d+)\}', body)
            trs[fid] = {"go": go.group(1) if go else None,
                        "rot": tuple(float(rot.group(k)) for k in range(1, 5)) if rot else (0, 0, 0, 1),
                        "pos": tuple(float(pos.group(k)) for k in range(1, 4)) if pos else (0, 0, 0),
                        "father": fa.group(1) if fa else "0"}
        i += 3
    name2fid = {gos.get(t["go"]): fid for fid, t in trs.items() if t["go"] in gos}
    tbl, relpath = {}, {}
    for fid, t in trs.items():
        name = gos.get(t["go"], "?")
        pfid = t["father"]
        pname = gos.get(trs[pfid]["go"]) if pfid in trs else None
        tbl[name] = (pname, t["rot"], t["pos"])
    # member = the bone whose father is 0 / outside
    member = None
    for name, (pname, _, _) in tbl.items():
        if pname is None:
            member = name
            break

    def path(name):
        parts = [name]
        cur = name
        while True:
            p = tbl.get(cur, (None,))[0]
            if not p or p not in tbl:
                break
            parts.append(p)
            cur = p
        return "/".join(reversed(parts))

    for name in tbl:
        full = path(name)
        relpath[name] = full[len(member) + 1:] if member and full.startswith(member + "/") else (
            "" if name == member else full)
    return tbl, relpath, member


def load_skeleton(prefab=None, skeleton_json=None):
    """
    Returns (tbl, relpath, core, member_example) where
      tbl[name]   = (parent_name, rot_xyzw, pos_xyz)
      relpath[name] = path from the member object, e.g. "Reference/Move/.../Hips"
      core        = list of bone names shared by SIFAC and SIFAS (to retarget)
    """
    if prefab:
        tbl, relpath, member = _parse_prefab(prefab)
        data = json.loads(Path(skeleton_json or DEFAULT_SKELETON).read_text(encoding="utf-8"))
        core = [c for c in data["core"] if c in tbl]
        return tbl, relpath, core, member
    data = json.loads(Path(skeleton_json or DEFAULT_SKELETON).read_text(encoding="utf-8"))
    tbl, relpath = {}, {}
    for b in data["bones"]:
        tbl[b["name"]] = (b["parent"], tuple(b["rot"]), tuple(b["pos"]))
        relpath[b["name"]] = b["rel_path"]
    return tbl, relpath, list(data["core"]), data.get("member_example", "ch0000_co0000_member")


# --------------------------------------------------------------------------- #
# Build the SIFAS rest skeleton in Blender
# --------------------------------------------------------------------------- #

def _depth(tbl, n):
    d, p = 0, tbl[n][0]
    while p is not None and p in tbl:
        d += 1
        p = tbl[p][0]
    return d


def build_sifas_armature(tbl, name="SIFAS_target"):
    B = _B()

    def u_local(n):
        _, q, pos = tbl[n]
        return Matrix.Translation(Vector(pos)) @ Quaternion((q[3], q[0], q[1], q[2])).to_matrix().to_4x4()

    cache = {}

    def u_world(n):
        if n in cache:
            return cache[n]
        p = tbl[n][0]
        W = u_local(n) if (p is None or p not in tbl) else u_world(p) @ u_local(n)
        cache[n] = W
        return W

    order = sorted(tbl.keys(), key=lambda n: _depth(tbl, n))
    ad = bpy.data.armatures.new(name)
    ob = bpy.data.objects.new(name, ad)
    bpy.context.collection.objects.link(ob)
    bpy.context.view_layer.objects.active = ob
    bpy.ops.object.mode_set(mode='EDIT')
    for n in order:
        eb = ad.edit_bones.new(n)
        Wb = B @ u_world(n)
        eb.head = Wb.translation
        eb.tail = Wb.translation + (Wb.to_3x3() @ Vector((0, 0.06, 0)))
        eb.matrix = Wb
        pn = tbl[n][0]
        if pn is not None and pn in ad.edit_bones:
            eb.parent = ad.edit_bones[pn]
    bpy.ops.object.mode_set(mode='OBJECT')
    bpy.context.view_layer.update()
    return ob, order


# --------------------------------------------------------------------------- #
# Unity-space extraction
# --------------------------------------------------------------------------- #

class _Extractor:
    """Pull Unity local rotation/position out of a posed Blender armature."""

    def __init__(self, ob, tbl):
        self.ob = ob
        self.tbl = tbl
        self.Binv = _B().inverted()

    def world(self, n):
        # full 4x4 in Unity space
        return self.Binv @ (self.ob.matrix_world @ self.ob.pose.bones[n].matrix)

    def local(self, n):
        """Return (rot_xyzw, pos_xyz) local to the Unity parent."""
        Wn = self.world(n)
        p = self.tbl[n][0]
        if p is not None and p in self.ob.pose.bones:
            L = self.world(p).inverted() @ Wn
        else:
            L = Wn
        q = L.to_quaternion()
        t = L.translation
        return (q.x, q.y, q.z, q.w), (t.x, t.y, t.z)


def self_test(ob, tbl):
    """Rest round-trip: extracted locals must match the prefab's own quats."""
    ex = _Extractor(ob, tbl)
    worst, wn = 0.0, None
    for n, (p, q, _) in tbl.items():
        if p is None or p not in ob.pose.bones:
            continue
        got, _pos = ex.local(n)
        d = abs(got[0] * q[0] + got[1] * q[1] + got[2] * q[2] + got[3] * q[3])
        d = math.degrees(2 * math.acos(min(1.0, d)))
        if d > worst:
            worst, wn = d, n
    return worst, wn


# --------------------------------------------------------------------------- #
# .anim writing
# --------------------------------------------------------------------------- #

def _g(v):
    """Compact float formatting Unity is happy to parse."""
    if v == 0:
        return "0"
    s = "%.9g" % v
    return s


def _finite_diff_tangents(times, vals):
    """Catmull-Rom-ish tangents per component for smooth C1 playback."""
    n = len(times)
    ncomp = len(vals[0])
    tin = [[0.0] * ncomp for _ in range(n)]
    tout = [[0.0] * ncomp for _ in range(n)]
    for i in range(n):
        for c in range(ncomp):
            if 0 < i < n - 1:
                dt = times[i + 1] - times[i - 1]
                s = (vals[i + 1][c] - vals[i - 1][c]) / dt if dt else 0.0
            elif i == 0 and n > 1:
                dt = times[1] - times[0]
                s = (vals[1][c] - vals[0][c]) / dt if dt else 0.0
            elif i == n - 1 and n > 1:
                dt = times[-1] - times[-2]
                s = (vals[-1][c] - vals[-2][c]) / dt if dt else 0.0
            else:
                s = 0.0
            tin[i][c] = s
            tout[i][c] = s
    return tin, tout


def _write_curve(out, path, times, vals, comps):
    """Write one rotation (comps='xyzw') or position (comps='xyz') curve."""
    tin, tout = _finite_diff_tangents(times, vals)
    out.append("  - curve:")
    out.append("      serializedVersion: 2")
    out.append("      m_Curve:")
    third = "0.33333334"
    for i, t in enumerate(times):
        v = vals[i]
        vk = ", ".join("%s: %s" % (comps[c], _g(v[c])) for c in range(len(comps)))
        ik = ", ".join("%s: %s" % (comps[c], _g(tin[i][c])) for c in range(len(comps)))
        ok = ", ".join("%s: %s" % (comps[c], _g(tout[i][c])) for c in range(len(comps)))
        w = ", ".join("%s: %s" % (comps[c], third) for c in range(len(comps)))
        out.append("      - serializedVersion: 3")
        out.append("        time: %s" % _g(t))
        out.append("        value: {%s}" % vk)
        out.append("        inSlope: {%s}" % ik)
        out.append("        outSlope: {%s}" % ok)
        out.append("        tangentMode: 0")
        out.append("        weightedMode: 0")
        out.append("        inWeight: {%s}" % w)
        out.append("        outWeight: {%s}" % w)
    out.append("      m_PreInfinity: 2")
    out.append("      m_PostInfinity: 2")
    out.append("      m_RotationOrder: 4")
    out.append("    path: %s" % path)


def write_anim(path_out, clip_name, times, rot_curves, pos_curves, fps):
    """
    rot_curves: list of (full_path, [ (x,y,z,w) per frame ])
    pos_curves: list of (full_path, [ (x,y,z)   per frame ])
    """
    stop = times[-1] if times else 0.0
    out = []
    out.append("%YAML 1.1")
    out.append("%TAG !u! tag:unity3d.com,2011:")
    out.append("--- !u!74 &7400000")
    out.append("AnimationClip:")
    out.append("  m_ObjectHideFlags: 0")
    out.append("  m_CorrespondingSourceObject: {fileID: 0}")
    out.append("  m_PrefabInstance: {fileID: 0}")
    out.append("  m_PrefabAsset: {fileID: 0}")
    out.append("  m_Name: %s" % clip_name)
    out.append("  serializedVersion: 6")
    out.append("  m_Legacy: 0")
    out.append("  m_Compressed: 0")
    out.append("  m_UseHighQualityCurve: 1")
    out.append("  m_RotationCurves:")
    for p, vals in rot_curves:
        _write_curve(out, p, times, vals, "xyzw")
    out.append("  m_CompressedRotationCurves: []")
    out.append("  m_EulerCurves: []")
    out.append("  m_PositionCurves:")
    for p, vals in pos_curves:
        _write_curve(out, p, times, vals, "xyz")
    out.append("  m_ScaleCurves: []")
    out.append("  m_FloatCurves: []")
    out.append("  m_PPtrCurves: []")
    out.append("  m_SampleRate: %d" % int(round(fps)))
    out.append("  m_WrapMode: 0")
    out.append("  m_Bounds:")
    out.append("    m_Center: {x: 0, y: 0, z: 0}")
    out.append("    m_Extent: {x: 0, y: 0, z: 0}")
    out.append("  m_ClipBindingConstant:")
    out.append("    genericBindings:")
    # attribute: 1=position, 2=rotation, 3=scale ; typeID 4 = Transform
    for p, _ in rot_curves:
        _binding(out, p, 2)
    for p, _ in pos_curves:
        _binding(out, p, 1)
    out.append("    pptrCurveMapping: []")
    out.append("  m_AnimationClipSettings:")
    out.append("    serializedVersion: 2")
    out.append("    m_AdditiveReferencePoseClip: {fileID: 0}")
    out.append("    m_AdditiveReferencePoseTime: 0")
    out.append("    m_StartTime: 0")
    out.append("    m_StopTime: %s" % _g(stop))
    out.append("    m_OrientationOffsetY: 0")
    out.append("    m_Level: 0")
    out.append("    m_CycleOffset: 0")
    out.append("    m_HasAdditiveReferencePose: 0")
    out.append("    m_LoopTime: 0")
    out.append("    m_LoopBlend: 0")
    out.append("    m_LoopBlendOrientation: 0")
    out.append("    m_LoopBlendPositionY: 0")
    out.append("    m_LoopBlendPositionXZ: 0")
    out.append("    m_KeepOriginalOrientation: 0")
    out.append("    m_KeepOriginalPositionY: 1")
    out.append("    m_KeepOriginalPositionXZ: 0")
    out.append("    m_HeightFromFeet: 0")
    out.append("    m_Mirror: 0")
    out.append("  m_EditorCurves: []")
    out.append("  m_EulerEditorCurves: []")
    out.append("  m_HasGenericRootTransform: 0")
    out.append("  m_HasMotionFloatCurves: 0")
    out.append("  m_Events: []")
    out.append("")
    Path(path_out).parent.mkdir(parents=True, exist_ok=True)
    Path(path_out).write_text("\n".join(out), encoding="utf-8")


def _binding(out, path, attribute):
    h = zlib.crc32(path.encode("utf-8")) & 0xffffffff
    out.append("    - serializedVersion: 2")
    out.append("      path: %d" % h)
    out.append("      attribute: %d" % attribute)
    out.append("      script: {fileID: 0}")
    out.append("      typeID: 4")
    out.append("      customType: 0")
    out.append("      isPPtrCurve: 0")


# --------------------------------------------------------------------------- #
# Retarget driver
# --------------------------------------------------------------------------- #

def _ensure_sign_continuity(seq):
    """Flip quaternion signs so neighbours stay on the same hemisphere."""
    for i in range(1, len(seq)):
        a, b = seq[i - 1], seq[i]
        if a[0] * b[0] + a[1] * b[1] + a[2] * b[2] + a[3] * b[3] < 0:
            seq[i] = (-b[0], -b[1], -b[2], -b[3])


# SIFAS roll/twist bones, and how much of which driver bone's twist they take.
# These bones do not exist in SIFAC, so a plain retarget leaves them at rest
# and the shoulder/elbow skin pinches ("candy-wrapper") at extreme twists.
# Real SIFAS game clips drive them: each roll bone rotates about the limb's
# own long axis (local +X; the roll bones rest at identity with the bone laid
# along -X) by a fixed fraction of its driver bone's twist about that same
# axis.  Measured from a shipped clip (ch0202): ArmRoll = -1/2 . twist(Arm)
# and ForeArmRoll = +1/2 . twist(Hand) -- the textbook half-twist split.
# Reproducing the rig's own formula spreads the twist and removes the pinch.
_TWIST_BONES = [
    ("LeftArmRoll", "LeftArm", -0.5),
    ("RightArmRoll", "RightArm", -0.5),
    ("LeftForeArmRoll", "LeftHand", 0.5),
    ("RightForeArmRoll", "RightHand", 0.5),
]


def _twist_about_x(q):
    """Signed twist angle (radians) of quaternion q=(x,y,z,w) about +X.

    Swing-twist decomposition: the twist part is the quaternion (x,0,0,w)
    normalised, whose angle is 2*atan2(x, w).
    """
    return 2.0 * math.atan2(q[0], q[3])


def _quat_product(a, b):
    x, y, z, w = a
    i, j, k, r = b
    return (w * i + x * r + y * k - z * j, w * j - x * k + y * r + z * i,
            w * k + x * j - y * i + z * r, w * r - x * i - y * j - z * k)


def _smooth_quat_seq(seq, window):
    """Light low-pass on a quaternion sequence.

    Hemisphere-aligned, triangular-weighted normalised average over a
    ``+/- window//2`` neighbourhood.  Softens genuinely fast motion (e.g. the
    arms, which a faithful retarget keeps sharp where Humanoid would clamp it)
    toward a smoother look, at a small cost in fidelity.  ``window`` is in
    frames; 0/1/2 are no-ops.
    """
    n = len(seq)
    if window < 3 or n < 3:
        return seq
    h = window // 2
    out = []
    for i in range(n):
        ref = seq[i]
        ax = ay = az = aw = 0.0
        for j in range(max(0, i - h), min(n, i + h + 1)):
            q = seq[j]
            s = 1.0 if (q[0] * ref[0] + q[1] * ref[1] + q[2] * ref[2] + q[3] * ref[3]) >= 0 else -1.0
            wt = 1.0 - abs(i - j) / (h + 1.0)
            ax += s * q[0] * wt; ay += s * q[1] * wt; az += s * q[2] * wt; aw += s * q[3] * wt
        nrm = math.sqrt(ax * ax + ay * ay + az * az + aw * aw) or 1.0
        out.append((ax / nrm, ay / nrm, az / nrm, aw / nrm))
    return out


def _twist_curves(rot_seq, full_path, tbl, strength=1.0):
    """Build roll-bone rotation curves from the driver bones' local twist.

    ``strength`` scales the measured half-twist factor: 1.0 = the game's own
    amount (ArmRoll = -1/2 . Arm, ForeArmRoll = +1/2 . Hand), 0.0 = none,
    >1.0 = exaggerated.  Lets you dial how strongly the shoulder/elbow skin is
    un-pinched.
    """
    curves = []
    for roll, drv, factor in _TWIST_BONES:
        if roll not in tbl or drv not in rot_seq:
            continue
        x, y, z, w = tbl[drv][1]
        driver_inverse = (-x, -y, -z, w)
        roll_bind = tbl[roll][1]
        seq = []
        twist = 0.0
        for q in rot_seq[drv]:
            current = _twist_about_x(_quat_product(driver_inverse, q))
            twist += math.remainder(current - twist, math.tau)
            half = 0.5 * factor * strength * twist
            seq.append(_quat_product(roll_bind, (math.sin(half), 0.0, 0.0, math.cos(half))))
        _ensure_sign_continuity(seq)
        curves.append((full_path(roll), seq))
    return curves


# --------------------------------------------------------------------------- #
# Multi-format export: bake the retargeted clip onto the SIFAS rig in Blender
# and hand it to Blender's own exporters (FBX / glTF / BVH).  The .anim path
# does not need this -- it writes Unity curves straight out -- but DCC formats
# want the motion as a real Action on the armature.
# --------------------------------------------------------------------------- #

# Output format names used by the CLI and exporters.
DCC_FORMATS = ("fbx", "glb", "gltf", "bvh")
EXPORT_FORMATS = ("anim", *DCC_FORMATS, "unity")
UNITY_BUNDLE_SUFFIXES = {".bundle", ".unity", ".unity3d"}
TRIM_MODES = ("front", "both", "back")


def _quat_wxyz(xyzw):
    return Quaternion((xyzw[3], xyzw[0], xyzw[1], xyzw[2]))


def _bake_prefab_action(ob, order, tbl, local_by_name, root_delta, times, fps,
                        verbose=True):
    """Keyframe ``ob`` (the rebuilt SIFAS rig) from the per-frame Unity-local
    quaternions in ``local_by_name`` (bone name -> [(x,y,z,w), ...]).  Only the
    animated bones are keyed; the rest stay at rest, which is what the motion
    assumes.  ``root_delta`` (or None) is a per-frame prefab-space Vector added
    to the object location so root/stage motion travels too.
    """
    B3 = _B().to_3x3()
    pr = {n: (ob.matrix_world @ ob.data.bones[n].matrix_local).to_3x3() for n in order}
    rest_local = {n: _quat_wxyz(tbl[n][1]) for n in order}
    for pb in ob.pose.bones:
        pb.rotation_mode = 'QUATERNION'
    anim_bones = [n for n in order if n in local_by_name]
    scene = bpy.context.scene
    last_kf = 0
    n_t = len(times)
    prog_step = max(1, n_t // 50)
    for fi in range(n_t):
        if verbose and (fi % prog_step == 0 or fi + 1 == n_t):
            print("[progress] bake %d/%d" % (fi + 1, n_t), flush=True)
        kf = int(round(times[fi] * fps))
        last_kf = kf
        Wu = {}

        def uw(n):
            if n in Wu:
                return Wu[n]
            p = tbl[n][0]
            seq = local_by_name.get(n)
            L = (_quat_wxyz(seq[fi]) if seq else rest_local[n]).to_matrix()
            Wu[n] = L if (p is None or p not in tbl) else uw(p) @ L
            return Wu[n]

        Wp = {n: B3 @ uw(n) for n in order}
        for n in anim_bones:
            par = ob.data.bones[n].parent
            pn = par.name if par else None
            Rpar = Wp[pn] if pn in Wp else Matrix.Identity(3)
            restp = pr[pn] if pn in pr else Matrix.Identity(3)
            rl = restp.inverted() @ pr[n]
            pb = ob.pose.bones[n]
            pb.rotation_quaternion = (rl.inverted() @ (Rpar.inverted() @ Wp[n])).to_quaternion()
            pb.keyframe_insert("rotation_quaternion", frame=kf)
        if root_delta is not None:
            ob.location = root_delta[fi]
            ob.keyframe_insert("location", frame=kf)
    scene.frame_start = 0
    scene.frame_end = max(1, last_kf)
    scene.render.fps = int(round(fps))
    scene.render.fps_base = 1.0


def _bake_onto_model(model_fbx, order, tbl, local_by_name, root_delta, times, fps,
                     ob_ref, verbose=True):
    """Bake the retargeted motion onto the user's *own* SIFAS model armature.

    Why not just export our rebuilt core skeleton?  Because an FBX/glTF clip
    stores each bone's rotation in that bone's **local axes**.  Our rebuilt rig
    and a real SIFAS model rig sit the same joints in the same places but give
    their bones different *roll* (local axis twist) -- so copying the local
    rotations by name across the two rigs twists the limbs (measured ~63 deg of
    error).  The fix is to drive the model by **absolute world orientation**:
    for each frame we point every shared bone exactly where the motion points,
    in the *model's* own space, and let Blender solve each bone's local value.
    That is invariant to the model's bone roll (measured 0 deg of error), so the
    exported FBX/glTF plays correctly on the model it was baked onto.

    Imports ``model_fbx`` (the SIFAS character, mesh + armature), keys its
    armature, and returns it ready to export.
    """
    before = set(bpy.data.objects)
    bpy.ops.import_scene.fbx(filepath=str(model_fbx))
    mob = next((o for o in bpy.data.objects
                if o not in before and o.type == 'ARMATURE'), None)
    if mob is None:
        raise RuntimeError("no armature found in target model %s" % model_fbx)

    B3 = _B().to_3x3()
    # global frame: our rebuilt (B3) space -> the model's space.  Same body-frame
    # alignment the retarget uses, so any facing/handedness difference between the
    # imported model and our rebuild is absorbed here rather than skewing limbs.
    try:
        A = _snap_signed_permutation(
            [list(r) for r in (_body_frame(mob) @ _body_frame(ob_ref).inverted())]
        ).to_3x3()
    except Exception:
        A = Matrix.Identity(3)
    mw_inv = mob.matrix_world.to_3x3().inverted()

    rest_local = {n: _quat_wxyz(tbl[n][1]) for n in order}
    for pb in mob.pose.bones:
        pb.rotation_mode = 'QUATERNION'
    drive = [n for n in order if n in mob.pose.bones]            # bones the model has
    by_depth = sorted(drive, key=lambda n: _depth(tbl, n))       # parents before children
    if verbose:
        print("[model] '%s': driving %d/%d shared bones; frame align A=%s"
              % (mob.name, len(drive), len(order),
                 [[int(x) for x in r] for r in A]))

    scene = bpy.context.scene
    last_kf = 0
    n_t = len(times)
    prog_step = max(1, n_t // 50)
    for fi in range(n_t):
        if verbose and (fi % prog_step == 0 or fi + 1 == n_t):
            print("[progress] model-bake %d/%d" % (fi + 1, n_t), flush=True)
        kf = int(round(times[fi] * fps))
        last_kf = kf
        Wu = {}

        def uw(n):
            if n in Wu:
                return Wu[n]
            p = tbl[n][0]
            seq = local_by_name.get(n)
            L = (_quat_wxyz(seq[fi]) if seq else rest_local[n]).to_matrix()
            Wu[n] = L if (p is None or p not in tbl) else uw(p) @ L
            return Wu[n]

        # absolute target orientation per bone, in the model's armature space
        tgt = {n: mw_inv @ (A @ (B3 @ uw(n))) for n in drive}
        cur_depth = None
        for n in by_depth:
            d = _depth(tbl, n)
            if cur_depth is not None and d != cur_depth:
                bpy.context.view_layer.update()   # children must see parents posed
            cur_depth = d
            pb = mob.pose.bones[n]
            M = pb.matrix.copy()                  # keep the bone's own translation
            R3 = tgt[n]
            for i in range(3):
                for j in range(3):
                    M[i][j] = R3[i][j]
            pb.matrix = M
        bpy.context.view_layer.update()
        for n in drive:
            mob.pose.bones[n].keyframe_insert("rotation_quaternion", frame=kf)
        if root_delta is not None:
            mob.location = A @ root_delta[fi]
            mob.keyframe_insert("location", frame=kf)
    scene.frame_start = 0
    scene.frame_end = max(1, last_kf)
    scene.render.fps = int(round(fps))
    scene.render.fps_base = 1.0
    return mob


def _export_formats(ob, out_base, formats, verbose=True):
    """Export the baked armature ``ob`` (and any mesh children) to each format."""
    scene = bpy.context.scene
    for o in bpy.data.objects:
        o.select_set(False)
    ob.select_set(True)
    for ch in ob.children_recursive:
        ch.select_set(True)
    bpy.context.view_layer.objects.active = ob
    os.makedirs(os.path.dirname(os.path.abspath(out_base)) or ".", exist_ok=True)
    written = []
    for fmt in formats:
        if fmt == "anim":
            continue
        path = "%s.%s" % (out_base, fmt)
        try:
            if fmt == "fbx":
                bpy.ops.export_scene.fbx(
                    filepath=path, use_selection=True,
                    object_types={'ARMATURE', 'MESH'},
                    add_leaf_bones=False, bake_anim=True,
                    bake_anim_use_all_bones=True, bake_anim_use_nla_strips=False,
                    bake_anim_use_all_actions=False, bake_anim_simplify_factor=0.0,
                    axis_forward='-Z', axis_up='Y')
            elif fmt in ("glb", "gltf"):
                bpy.ops.export_scene.gltf(
                    filepath=path,
                    export_format='GLB' if fmt == "glb" else 'GLTF_SEPARATE',
                    use_selection=True, export_animations=True,
                    export_frame_range=True, export_yup=True)
            elif fmt == "bvh":
                # BVH stores joints as offset vectors with no per-bone roll, so
                # it cannot represent this rig's bone orientations: a round-trip
                # is tens of degrees off and many tools refuse the zero-length
                # leaf joints.  Kept for completeness, but warn -- prefer fbx/glb.
                print("[warn] BVH cannot carry this rig's bone orientations "
                      "(no per-joint roll); the result is approximate and may "
                      "not import cleanly. Prefer fbx/glb.")
                bpy.ops.export_anim.bvh(
                    filepath=path, frame_start=scene.frame_start,
                    frame_end=scene.frame_end, root_transform_only=False)
            else:
                print("[warn] unknown export format: %s" % fmt)
                continue
            written.append(path)
            if verbose:
                print("[ok] %s" % path)
        except Exception as e:  # one bad exporter shouldn't sink the rest
            print("[fail] export %s: %s" % (fmt, e))
    return written



def _output_formats(formats, bundle_template, bundle_target):
    formats = tuple(formats) if formats else ("anim",)
    bad = [f for f in formats if f not in EXPORT_FORMATS]
    if bad:
        raise ValueError("unknown export format(s): %s (known: %s)"
                         % (", ".join(bad), ", ".join(EXPORT_FORMATS)))
    if bundle_template and "unity" not in formats:
        return (*formats, "unity")
    if not bundle_template and ("unity" in formats or bundle_target is not None):
        raise ValueError("Unity bundle output and --bundle-target require --bundle-template")
    return formats


def _trim_frame_range(first, last, fps, song_length, mode):
    """Return the inclusive window on the source frame grid."""
    if first > last:
        raise ValueError("first source frame must not follow the last frame")
    if mode not in TRIM_MODES:
        raise ValueError("unknown trim mode: %s (expected front, both or back)" % mode)
    if not math.isfinite(fps) or fps <= 0:
        raise ValueError("source frame rate must be positive and finite")
    if song_length is None:
        return first, last
    if not math.isfinite(song_length):
        raise ValueError("song length must be finite")
    total = last - first
    if song_length <= 0 or song_length >= total / fps:
        return first, last
    overflow = total - round(song_length * fps)
    if mode == "front":
        return first + overflow, last
    if mode == "back":
        return first, last - overflow
    cut_front = overflow // 2
    return first + cut_front, last - (overflow - cut_front)


def _stage_position_curves(tbl, full_path, hip_positions):
    """Drive the stock stage root and pelvis using their separate translation lanes.

    This is the stock SIFAS form and the default for every root-motion bake: the horizontal travel goes on
    Reference/Move localPosition (Y 0) and Hips_Position keeps X/Z constant at its rig rest (only the pelvis height
    moves). Move is the node that the suit's LiveCoreMemberNodeScaling scales; travel written on its child
    Hips_Position would be multiplied by that scale (a different distance for every character / costume), and a
    clip that divides it by one suit's value is right for that suit only. sifac_anim_to_bundle refuses both
    (nodescale_safe gate R2 / R5).
    """
    hip_parent, _, hip_rest = tbl["Hips_Position"]
    neutral = (0., 0., 0., 1.), (0., 0., 0.)
    if (hip_parent != "Move" or tbl.get("Move") != ("Reference", *neutral)
            or tbl.get("Reference", (None, None, None))[1:] != neutral):
        raise ValueError("Travel on Reference/Move needs the stock SIFAS Reference/Move/Hips_Position rig "
                         "(--legacy-hips-position-travel bakes a non-stock rig; sifac_anim_to_bundle refuses it).")
    rest_x, _, rest_z = hip_rest
    move = [(x - rest_x, 0., z - rest_z) for x, _, z in hip_positions]
    pelvis = [(rest_x, y, rest_z) for _, y, _ in hip_positions]
    return [(full_path("Move"), move), (full_path("Hips_Position"), pelvis)]


DROPPED_TRACKS_SCHEMA = "sifac-dropped-tracks/1"


def dropped_tracks_document(source, motion, source_rest):
    """The --drop-unbound-tracks report: the authored tracks of the take whose bone the source bind lacks, which the
    retarget skipped (MotionSource.dropped), with their key counts. An empty "dropped" list: every track bound."""
    return {"schema": DROPPED_TRACKS_SCHEMA, "motion": Path(motion).name,
            "sourceRest": Path(source_rest).name if source_rest else None, "take": source.take,
            "activeTracks": source.active_tracks, "boundTracks": source.active_tracks - len(source.dropped),
            "dropped": [{"bone": item.bone, "track": item.track,
                         "keys": dict(zip(("translation", "rotation", "scale"), item.keys))}
                        for item in source.dropped]}


def retarget_file(sifac_fbx, out_anim, member, clip_name=None,
                  prefab=None, skeleton_json=None,
                  frame_start=None, frame_end=None, step=1,
                  root_motion=True, twist_bones=True, twist_strength=1.0,
                  smooth=0, formats=("anim",), target_model=None,
                  song_length=None, verbose=True, source_rest=None, take=None,
                  bundle_template=None, bundle_target=None, *, trim_mode="front",
                  audio_samples=None, audio_rate=None, preserve_shoulder_bind=True,
                  source_stage_placement=False, legacy_hips_position_travel=False, dropped_tracks_report=None):
    """dropped_tracks_report: a JSON path. When given, authored tracks whose bone the source bind lacks are skipped
    instead of refused (BMARC input), and dropped_tracks_document is written there once the outputs are written."""
    formats = _output_formats(formats, bundle_template, bundle_target)
    use_audio_clock = audio_samples is not None or audio_rate is not None
    if source_stage_placement and not root_motion:
        raise ValueError("Source stage placement requires Hips translation.")
    if source_stage_placement and legacy_hips_position_travel:
        raise ValueError("Source stage placement writes the travel on Reference/Move; drop --legacy-hips-position-travel.")
    if use_audio_clock and (frame_end is not None or song_length is not None):
        raise ValueError("Use the exact audio clock or manual motion trimming.")
    out_base = os.path.splitext(str(out_anim))[0]
    if "unity" in formats:
        from sifac_anim_to_bundle import HAVE_UNITYPY, inject_curves, sampled_clip

        if not HAVE_UNITYPY:
            raise RuntimeError("UnityPy is required for Unity bundle output (pip install UnityPy).")
        bundle_path = Path(out_anim)
        if bundle_path.suffix.lower() not in UNITY_BUNDLE_SUFFIXES:
            bundle_path = Path(out_base + ".bundle")
        bundle_template = Path(bundle_template).resolve()
        if not bundle_template.is_file():
            raise ValueError("Unity bundle template must be an existing file")
        if bundle_path.resolve() == bundle_template:
            raise ValueError("choose a Unity bundle output path other than its template")
    if not HAVE_BPY:
        raise RuntimeError("Blender's bpy module is required (pip install bpy).")
    from sifac_motion_source import read_motion
    from sifac_pose_geometry import pose_calibration
    tbl, relpath, core, _ = load_skeleton(prefab, skeleton_json)
    # Real SIFAS game clips bind transforms by paths RELATIVE TO THE MEMBER
    # object (the one that carries the Animator): "Reference/Move/.../Hips".
    # So no member prefix by default -- that was why the clip drove nothing.
    # `--member NAME` is only for setups whose Animator sits ABOVE the member.
    member = member or ""

    def full_path(n):
        rp = relpath.get(n, n) or n
        return "%s/%s" % (member, rp) if member else rp

    bpy.ops.wm.read_factory_settings(use_empty=True)
    source = read_motion(sifac_fbx, source_rest, take, drop_unbound_tracks=dropped_tracks_report is not None)
    dropped = dropped_tracks_document(source, sifac_fbx, source_rest) if dropped_tracks_report is not None else None
    if verbose and dropped and dropped["dropped"]:
        print("[drop] %d authored track(s) without a bone in the source bind, not retargeted: %s"
              % (len(dropped["dropped"]), ", ".join(item["bone"] for item in dropped["dropped"])))
    fps = source.fps
    f0, f1 = source.start, source.stop
    f0 = int(math.ceil(f0)) if frame_start is None else int(frame_start)
    f1 = int(math.floor(f1)) if frame_end is None else int(frame_end)
    if use_audio_clock:
        from sifac_bmarc_batch import audio_source_end

        f1 = audio_source_end(frame_start, audio_samples, audio_rate, fps)
    if not math.isfinite(fps) or fps <= 0 or f0 > f1 or f0 < source.start or f1 > source.stop:
        if use_audio_clock:
            raise ValueError(f"The source take does not cover audio-aligned frames {f0}..{f1}.")
        raise ValueError("Choose a frame range inside the source take.")
    if verbose and use_audio_clock:
        print(f"[clock] {audio_samples}/{audio_rate} s audio ({audio_samples / audio_rate:.9f} s), "
              f"authored frames {f0}..{f1} at {fps:g} fps")

    start, end = f0, f1
    f0, f1 = _trim_frame_range(start, end, fps, song_length, trim_mode)
    trimmed = (f0, f1) != (start, end)
    if verbose and song_length is not None and song_length > 0:
        if trimmed:
            print("[trim] %s: cut %d front + %d back (keep frames %d..%d = %.2fs)"
                  % (trim_mode, f0 - start, end - f1, f0, f1, (f1 - f0) / fps))
        else:
            print("[trim] source %.2fs: no trim needed" % ((end - start) / fps))

    ob, order = build_sifas_armature(tbl)
    target_bind = {n: ob.matrix_world @ ob.data.bones[n].matrix_local for n in order}
    shared = (set(core) | {"LeftToeBase"}) & target_bind.keys() & source.bind.keys()

    worst, wn = self_test(ob, tbl)
    if verbose:
        print("[selftest] rest round-trip max error %.4f deg (worst %s)" % (worst, wn))
    if worst > 1.0:
        print("[warn] rest round-trip error is high (%.3f deg) -- check the skeleton." % worst)

    B3 = _B().to_3x3()
    G3 = B3 @ source.to_unity
    Binv3 = B3.inverted()
    evaluate_pose = pose_calibration(source.bind, target_bind, G3, preserve_shoulder_bind=preserve_shoulder_bind)
    target_rest = {name: matrix.to_quaternion().to_matrix() for name, matrix in target_bind.items()}
    if verbose:
        print("[align] authored world axes = %s" % [[round(x) for x in r] for r in G3])

    rot_bones = [n for n in order if n in shared and tbl[n][0] is not None]
    rot_seq = {n: [] for n in rot_bones}
    times = []

    # Root (stage) motion is carried by Hips_Position in real SIFAS clips, not
    # by Hips.  We transfer it from the SIFAC pelvis trajectory: per frame, the
    # SIFAC Hips world delta from frame 0, moved into the prefab frame (G) then
    # Unity space, dropped into Hips_Position's local frame (height-scaled).
    hp = "Hips_Position"
    do_root = (root_motion and hp in tbl and "Hips" in source.bind)
    if source_stage_placement and not do_root:
        raise ValueError("Source stage placement needs both the target Hips_Position and original Hips.")
    if do_root:
        hp_parent = tbl[hp][0]
        hp_rest = Vector(tbl[hp][2])
        ex0 = _Extractor(ob, tbl)
        hp_par_rot = ex0.world(hp_parent).to_3x3() if hp_parent in ob.pose.bones else Matrix.Identity(3)
        # Scale the SIFAC hips travel into SIFAS proportions by the ratio of the
        # two rigs' actual SIZE (Hips->Head length), which is axis-independent.
        # The old proxy -- the hips' rest Z coordinate -- breaks when the
        # imported SIFAC rig stands along a different axis: its Hips-Z is then
        # ~0 (or negative), so sifas_z/sifac_z blows up (e.g. -52) and any clip
        # that actually travels flings the character hundreds of units across
        # the stage (and flips its direction).  Hips->Head length is ~the same
        # on both rigs (so rscale ~= 1) and stays correct whatever the import
        # scale or orientation.
        rscale = 1.0
        if "Head" in source.bind and {"Head", "Hips"} <= target_bind.keys():
            sifac_size = (source.bind["Head"].translation - source.bind["Hips"].translation).length
            sifas_size = (target_bind["Head"].translation - target_bind["Hips"].translation).length
            if sifac_size > 1e-6:
                rscale = sifas_size / sifac_size
        baseline = None
        if source_stage_placement:
            source_to_unity = Binv3 @ G3
            source_rest_y = (source_to_unity @ source.bind["Hips"].translation).y
            target_rest_hips = Binv3 @ target_bind["Hips"].translation
        hp_pos = []
        root_delta = []  # per-frame prefab-space Vector, for DCC bakes

    frames = list(range(f0, f1 + 1, max(1, step)))
    if frames[-1] != f1:
        frames.append(f1)
    n_frames = len(frames)
    prog_step = max(1, n_frames // 50)   # ~2% granularity
    for i, f in enumerate(frames):
        pose = source.pose_at(f)
        times.append((f - f0) / fps)
        if verbose and (i % prog_step == 0 or i + 1 == n_frames):
            print("[progress] retarget %d/%d" % (i + 1, n_frames), flush=True)
        anatomical = evaluate_pose(pose)
        world = {}
        for name in order:
            parent = tbl[name][0]
            if name in shared:
                world[name] = anatomical[name]
            elif parent in world:
                world[name] = world[parent] @ (target_rest[parent].transposed() @ target_rest[name])
            else:
                world[name] = target_rest[name]
        unity_world = {name: Binv3 @ matrix for name, matrix in world.items()}
        for n in rot_bones:
            p = tbl[n][0]
            L = unity_world[p].transposed() @ unity_world[n] if p in unity_world else unity_world[n]
            q = L.to_quaternion()
            rot_seq[n].append((q.x, q.y, q.z, q.w))
        if do_root:
            w = pose["Hips"].translation
            if source_stage_placement:
                authored = source_to_unity @ w
                # Preserve the shared stage plane for all members. Use the
                # rig height ratio only for displacement relative to the
                # source rest height, including a crouch at the cut-in.
                d_unity = Vector((authored.x - target_rest_hips.x,
                                  (authored.y - source_rest_y) * rscale,
                                  authored.z - target_rest_hips.z))
                d_prefab = B3 @ d_unity
            else:
                if baseline is None:
                    baseline = w.copy()
                d_prefab = G3 @ ((w - baseline) * rscale)
                d_unity = Binv3 @ d_prefab
            local = hp_rest + (hp_par_rot.inverted() @ d_unity)
            hp_pos.append((local.x, local.y, local.z))
            root_delta.append(d_prefab)

    del source
    for n in rot_bones:
        _ensure_sign_continuity(rot_seq[n])

    if smooth and smooth >= 3:
        for n in rot_bones:
            rot_seq[n] = _smooth_quat_seq(rot_seq[n], smooth)
        if verbose:
            print("[smooth] low-pass window %d frames applied to %d curves"
                  % (smooth, len(rot_bones)))

    # name-keyed locals (for the .anim *and* the DCC bake)
    local_by_name = {n: rot_seq[n] for n in rot_bones}
    rot_curves = [(full_path(n), rot_seq[n]) for n in rot_bones]
    if twist_bones and twist_strength != 0.0:
        roll_curves = _twist_curves(rot_seq, full_path, tbl, twist_strength)
        rot_curves.extend(roll_curves)
        for p, seq in roll_curves:
            local_by_name[p.split("/")[-1]] = seq
        if verbose and roll_curves:
            print("[twist] added %d roll-bone curves x%.2f (%s)"
                  % (len(roll_curves), twist_strength,
                     ", ".join(p.split("/")[-1] for p, _ in roll_curves)))
    pos_curves = []
    if do_root and not legacy_hips_position_travel:
        # stock form for every root-motion bake (relative or --source-stage-placement): travel on Move
        pos_curves = _stage_position_curves(tbl, full_path, hp_pos)
    elif do_root:
        print("[warn] --legacy-hips-position-travel: the travel is on Hips_Position, so the suit's Move scale "
              "scales it; sifac_anim_to_bundle refuses this clip.")
        pos_curves.append((full_path(hp), hp_pos))

    clip_name = clip_name or Path(sifac_fbx).stem
    written = []
    if "anim" in formats:
        anim_path = out_anim if str(out_anim).lower().endswith(".anim") else out_base + ".anim"
        write_anim(anim_path, clip_name, times, rot_curves, pos_curves, fps=60)
        written.append(anim_path)
        if do_root:
            # the node-scaling gate of sifac_anim_to_bundle proves the .anim root lanes against these
            from sifac_anim_to_bundle import source_root_path, write_source_root

            root_path = write_source_root(source_root_path(anim_path), clip_name, times, hp_pos)
        if verbose:
            print("[ok] %s  (%d frames, %d rotation curves, %d position curves)"
                  % (anim_path, len(frames), len(rot_curves), len(pos_curves)))
            if do_root:
                print("[ok] %s  (source root for the node-scaling gate)" % root_path)

    if "unity" in formats:
        curves = sampled_clip(clip_name, times, rot_curves, pos_curves)
        # hp_pos is the pelvis relative to the member root at Move scale 1 (Reference/Move is neutral): the
        # gate requires Move + Hips_Position in the written clip to give it back on every frame (no division)
        inject_curves(bundle_template, curves, bundle_path, target=bundle_target, verbose=verbose,
                      source_travel=list(zip(times, hp_pos)) if do_root else None)
        written.append(str(bundle_path))

    # Other formats: bake the motion onto a SIFAS rig and export via Blender.
    dcc = [f for f in formats if f in DCC_FORMATS]
    if dcc:
        # Drop everything except our rebuilt SIFAS rig first.  The imported SIFAC
        # *source* armature carries hundreds of hair/skirt/accessory/dynamic
        # bones plus its own imported action; if it lingers in the scene the
        # glTF/FBX exporters try to evaluate that action and spew one
        # "Animation target pose.bones[...] not found" warning per bone.  Purge
        # the stray actions too, so the only animation exported is the clean
        # clip the bake is about to create.
        for o in list(bpy.data.objects):
            if o is not ob:
                bpy.data.objects.remove(o, do_unlink=True)
        for act in list(bpy.data.actions):
            bpy.data.actions.remove(act)
        if target_model:
            # Bake onto the user's OWN model (mesh + armature) by absolute world
            # orientation -- robust to the model's bone roll, so the FBX/glTF
            # plays correctly on it.  Exports the animated model itself.
            export_ob = _bake_onto_model(
                target_model, order, tbl, local_by_name,
                root_delta if do_root else None, times, fps, ob, verbose=verbose)
        else:
            # No model given: bake onto our rebuilt core skeleton.  This clip is
            # faithful *on this skeleton*, but its bone-local rotations only map
            # cleanly onto a rig with identical bone axes -- pass --target-model
            # to bake straight onto your SIFAS character instead.
            if verbose:
                print("[note] no --target-model: exporting the rebuilt core "
                      "skeleton. To drive your own SIFAS model, pass "
                      "--target-model your_model.fbx (avoids limb twisting).")
            _bake_prefab_action(ob, order, tbl, local_by_name,
                                root_delta if do_root else None, times, fps,
                                verbose=verbose)
            export_ob = ob
        written += _export_formats(export_ob, out_base, dcc, verbose=verbose)

    if dropped is not None:
        Path(dropped_tracks_report).write_text(json.dumps(dropped, indent=1) + "\n", encoding="utf-8")
        if verbose:
            print("[ok] %s  (dropped-track report)" % dropped_tracks_report)
    return written if len(written) != 1 else written[0]


# --------------------------------------------------------------------------- #
# CLI
# --------------------------------------------------------------------------- #

def _argv():
    # support `blender -b --python this.py -- <args>`
    if "--" in sys.argv:
        return sys.argv[sys.argv.index("--") + 1:]
    return sys.argv[1:]


def _run_bmarc_batch(args, formats):
    from sifac_bmarc_batch import plan_batch

    jobs = plan_batch(args.batch, args.models_dir, args.outdir or "anim_out",
                      profile_file=args.profiles, take=args.take, formats=formats, resolve_formats=_output_formats,
                      song_clock_file=args.song_clocks,
                      defaults={"member": args.member, "prefab": args.prefab, "skeleton": args.skeleton,
                                "target_model": args.target_model, "bundle_template": args.bundle_template,
                                "bundle_target": args.bundle_target})
    failures = sum(job["status"] != "ready" for job in jobs)
    if args.plan_only:
        print(json.dumps({"jobs": jobs}, ensure_ascii=False, indent=2))
        return int(failures > 0)

    for job in jobs:
        motion = Path(job["motion"])
        if job["status"] != "ready":
            print(f"[review] {motion}: {job['reason']}", file=sys.stderr)
            continue
        options = job["options"]
        out = Path(job["output"])
        try:
            out.parent.mkdir(parents=True, exist_ok=True)
            retarget_file(motion, out, options.get("member"), clip_name=motion.stem,
                          prefab=options.get("prefab"), skeleton_json=options.get("skeleton"),
                          frame_start=job.get("source_start", args.start), frame_end=job.get("source_end", args.end),
                          step=args.step,
                          root_motion=not args.no_root_motion, twist_bones=not args.no_twist_bones,
                          twist_strength=args.twist_strength, smooth=args.smooth, formats=job["formats"],
                          target_model=options.get("target_model"), song_length=args.song_length,
                          trim_mode=args.trim_mode, preserve_shoulder_bind=not args.source_world_shoulders,
                          source_stage_placement=args.source_stage_placement,
                          legacy_hips_position_travel=args.legacy_hips_position_travel,
                          source_rest=options["source_rest"], take=job["take"],
                          bundle_template=options.get("bundle_template"), bundle_target=options.get("bundle_target"))
        except Exception as exc:  # Other actors can still finish the batch.
            print(f"[fail] {motion}: {exc}", file=sys.stderr)
            failures += 1
    return int(failures > 0)


def main():
    ap = argparse.ArgumentParser(description="Retarget SIFAC motion to SIFAS animation without Unity")
    ap.add_argument("--sifac", help="source SIFAC animation BMARC or FBX")
    ap.add_argument("--source-rest", metavar="MODEL", help="original SIFAC model in the same format as the motion")
    ap.add_argument("--take", metavar="NAME", help="skeletal take name for a BMARC with multiple animations")
    ap.add_argument("--out", help="single output path or base name for multiple formats")
    ap.add_argument("--batch", help="folder of motions (FBX or same-rest by default, BMARC with --models-dir)")
    ap.add_argument("--outdir", help="output folder for --batch")
    ap.add_argument("--models-dir", help="original SIFAC model tree for strict multi-character BMARC batch matching")
    ap.add_argument("--song-clocks", help="JSON mapping song IDs to raw start/end frames or raw start and exact audio counts")
    ap.add_argument("--profiles", help="JSON object of optional per-cast source and target paths, keyed like 01_honoka")
    ap.add_argument("--plan-only", action="store_true", help="print the strict BMARC batch plan without writing outputs")
    ap.add_argument("--member", default=None,
                    help="optional path prefix. Real SIFAS clips bind relative "
                         "to the member object (Animator on the member), so the "
                         "default is NO prefix. Only set this (e.g. "
                         "ch0004_co0019_member) if your Animator sits above it.")
    ap.add_argument("--name", default=None, help="clip name (default: file stem)")
    ap.add_argument("--prefab", default=None,
                    help="optional SIFAS member .prefab to use instead of bundled skeleton")
    ap.add_argument("--skeleton", default=None, help="override bundled skeleton JSON")
    ap.add_argument("--start", type=int, default=None, help="first frame (source)")
    ap.add_argument("--end", type=int, default=None, help="last frame (source)")
    ap.add_argument("--audio-samples", type=int, metavar="COUNT",
                    help="decoded soundtrack sample frames per channel, used with --audio-rate and --start")
    ap.add_argument("--audio-rate", type=int, metavar="HZ",
                    help="sample rate of that soundtrack; derives the inclusive motion end at the authored frame rate")
    ap.add_argument("--step", type=int, default=1, help="frame step (decimate)")
    ap.add_argument("--no-root-motion", action="store_true", help="skip Hips translation")
    ap.add_argument("--source-stage-placement", action="store_true",
                    help="retain each source performer's position on the shared source stage")
    ap.add_argument("--legacy-hips-position-travel", action="store_true",
                    help="write the horizontal travel on Hips_Position instead of Reference/Move (pre-node-scaling "
                         "form, for a non-stock rig only: the suit's Move scale then scales the travel, and "
                         "sifac_anim_to_bundle refuses the clip)")
    ap.add_argument("--no-twist-bones", action="store_true",
                    help="skip driving the roll/twist bones (ArmRoll/ForeArmRoll); "
                         "leaving them at rest can pinch the shoulder/elbow skin")
    ap.add_argument("--twist-strength", type=float, default=1.0, metavar="X",
                    help="how strongly to drive the roll bones: 1.0 = the game's "
                         "own half-twist amount (default), 0 = none, >1 = stronger.")
    ap.add_argument("--source-world-shoulders", action="store_true",
                    help="use the arcade clavicle world direction for comparison; normally preserve the target bind")
    ap.add_argument("--smooth", type=int, default=0, metavar="FRAMES",
                    help="optional low-pass window (frames) to soften fast motion "
                         "(mostly the arms) toward a Humanoid-like feel; 0 = off "
                         "(faithful). Try 3 or 5 for a light touch.")
    ap.add_argument("--format", default="anim", metavar="LIST",
                    help="comma-separated output formats: %s (default: anim). "
                         "e.g. --format anim,fbx,glb" % ",".join(EXPORT_FORMATS))
    ap.add_argument("--bundle-template", metavar="BUNDLE",
                    help="also write a native Unity animation bundle using this extracted template; "
                         "use --format unity for bundle-only output")
    ap.add_argument("--bundle-target", metavar="CLIP",
                    help="name of the template AnimationClip to replace (default: first)")
    ap.add_argument("--target-model", default=None, metavar="FBX",
                    help="for fbx/glb/bvh export: your SIFAS character FBX (mesh "
                         "+ armature). The motion is baked straight onto it by "
                         "absolute world orientation, so it plays correctly on "
                         "your model. Without this the bare rebuilt skeleton is "
                         "exported and its bone-local rotations will twist a rig "
                         "with different bone axes. (.anim ignores this.)")
    ap.add_argument("--drop-unbound-tracks", metavar="REPORT", dest="dropped_tracks_report",
                    help="one BMARC motion: skip authored tracks whose bone the source bind (--source-rest) lacks "
                         "instead of refusing the take, and write their names and key counts to the JSON file "
                         "REPORT (written with the outputs; an empty list when every track binds). The cast check "
                         "and the bind's articulation check still refuse.")
    ap.add_argument("--song-length", type=float, default=None, metavar="SEC",
                    help="target SIFAS song length in seconds. Longer clips are "
                         "trimmed to the nearest source frame; 0 disables trimming.")
    ap.add_argument("--trim-mode", choices=TRIM_MODES, default="front",
                    help="which end to cut with --song-length: front keeps the tail "
                         "(default), both keeps the middle, back keeps the start")
    args = ap.parse_args(_argv())
    if args.song_length is not None and not math.isfinite(args.song_length):
        ap.error("--song-length must be finite")
    if args.start is not None and args.end is not None and args.start > args.end:
        ap.error("--start must not follow --end")
    if args.audio_samples is not None or args.audio_rate is not None:
        if (not args.sifac or args.batch or args.start is None or args.start < 0
                or (args.audio_samples or 0) <= 0 or (args.audio_rate or 0) <= 0):
            ap.error("Use --audio-samples and --audio-rate with positive integers and an aligned --start for one motion.")
        if args.end is not None or args.song_length is not None:
            ap.error("Use the exact audio clock or manual motion trimming.")
    formats = [f.strip().lower() for f in args.format.split(",") if f.strip()]
    if args.dropped_tracks_report is not None and (args.batch or not args.sifac):
        ap.error("--drop-unbound-tracks takes one motion (--sifac), not a --batch.")
    if args.models_dir or args.profiles or args.plan_only or args.song_clocks:
        if not args.batch or not args.models_dir or args.source_rest or args.sifac:
            ap.error("Strict BMARC planning needs --batch and --models-dir without --source-rest or --sifac.")
        if args.song_clocks and any(value is not None for value in (args.start, args.end, args.song_length)):
            ap.error("Use the per-song clock ranges or the global trim options.")
        try:
            return _run_bmarc_batch(args, formats)
        except (OSError, ValueError) as error:
            ap.error(str(error))
    try:
        formats = _output_formats(formats, args.bundle_template, args.bundle_target)
    except ValueError as error:
        ap.error(str(error))

    if args.batch:
        base = Path(args.batch)
        outdir = Path(args.outdir or "anim_out")
        outdir.mkdir(parents=True, exist_ok=True)
        # Recurse into subfolders -- a SIFAC motion dump nests the .fbx files,
        # so a top-level-only scan found nothing ("no .fbx files").  Mirror the
        # source subfolder layout in the output so same-named files in different
        # folders don't collide.
        source_rest = Path(args.source_rest).resolve() if args.source_rest else None
        suffix = source_rest.suffix.lower() if source_rest is not None else ".fbx"
        if suffix not in {".bmarc", ".fbx"}:
            ap.error("--source-rest must be a BMARC or FBX model")
        files = sorted(p for p in base.rglob("*")
                       if p.is_file() and p.suffix.lower() == suffix and p.resolve() != source_rest)
        if not files:
            print(f"no {suffix} files under {base} (searched subfolders too)")
            return 1
        print(f"[batch] {len(files)} {suffix} file(s) under {base}")
        failures = 0
        for fb in files:
            try:
                rel = fb.relative_to(base).with_suffix(".anim")
            except ValueError:
                rel = Path(fb.stem + ".anim")
            out = outdir / rel
            out.parent.mkdir(parents=True, exist_ok=True)
            try:
                retarget_file(fb, out, args.member, clip_name=fb.stem,
                              prefab=args.prefab, skeleton_json=args.skeleton,
                              frame_start=args.start, frame_end=args.end,
                              step=args.step, root_motion=not args.no_root_motion,
                              twist_bones=not args.no_twist_bones,
                              twist_strength=args.twist_strength,
                              smooth=args.smooth, formats=formats,
                              target_model=args.target_model,
                              song_length=args.song_length, trim_mode=args.trim_mode,
                              source_rest=source_rest, take=args.take,
                              bundle_template=args.bundle_template, bundle_target=args.bundle_target,
                              preserve_shoulder_bind=not args.source_world_shoulders,
                              source_stage_placement=args.source_stage_placement,
                              legacy_hips_position_travel=args.legacy_hips_position_travel)
            except Exception as e:  # keep going through the batch
                print("[fail] %s: %s" % (fb.name, e))
                failures += 1
        return int(failures > 0)

    if not args.sifac or not args.out:
        ap.error("--sifac and --out are required (or use --batch/--outdir)")
    retarget_file(args.sifac, args.out, args.member, clip_name=args.name,
                  prefab=args.prefab, skeleton_json=args.skeleton,
                  frame_start=args.start, frame_end=args.end,
                  step=args.step, root_motion=not args.no_root_motion,
                  twist_bones=not args.no_twist_bones,
                  twist_strength=args.twist_strength,
                  smooth=args.smooth, formats=formats,
                  target_model=args.target_model,
                  song_length=args.song_length, trim_mode=args.trim_mode,
                  source_rest=args.source_rest, take=args.take,
                  bundle_template=args.bundle_template, bundle_target=args.bundle_target,
                  audio_samples=args.audio_samples, audio_rate=args.audio_rate,
                  preserve_shoulder_bind=not args.source_world_shoulders,
                  source_stage_placement=args.source_stage_placement,
                  legacy_hips_position_travel=args.legacy_hips_position_travel,
                  dropped_tracks_report=args.dropped_tracks_report)
    return 0


if __name__ == "__main__":
    sys.exit(main())
