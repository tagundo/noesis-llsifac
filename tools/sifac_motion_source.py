"""Read authored SIFAC poses separately from the original model's bind rig."""

from dataclasses import dataclass
from math import isfinite, pi
from pathlib import Path
from typing import Callable

import bpy
from mathutils import Matrix, Quaternion, Vector

from sifac_bmarc import parse_bmarc
from sifac_bmarc_batch import check_motion_binding
from sifac_fbx_bpy import _M, _sample


_ALIASES = {"LeftToebase_": "LeftToeBase", "L_Toe0Nub": "LeftToeBase_End",
            "R_Toe0Nub": "RightToeBase_End", "HeadNub": "Head_End"}
SUFFIXES = {".bmarc", ".fbx"}
_TO_UNITY = Matrix.Diagonal((1, 1, -1))
_Y_UP_TO_BLENDER = Matrix.Rotation(pi / 2, 3, "X")


@dataclass(frozen=True)
class MotionSource:
    bind: dict
    pose_at: Callable
    start: float
    stop: float
    fps: float
    to_unity: Matrix


def _canonical(name):
    return _ALIASES.get(name, name)


def _read_archive(path):
    path = Path(path)
    return parse_bmarc(path.read_bytes(), path.stem)


def _ordered_keys(keys):
    if all(keys[i - 1][0] < keys[i][0] for i in range(1, len(keys))):
        return keys
    return sorted(dict(keys).items())


def _read_bmarc(path, rest_path, take):
    motion = None if rest_path else _read_archive(path)
    model = _read_archive(rest_path).model if rest_path else motion.model
    if model is None or not model.bones:
        raise ValueError("Select the original SIFAC model BMARC with --source-rest for motion-only BMARC input.")
    bind, indices, parents, local = {}, {}, {}, {}
    for bone in model.bones:
        name = _canonical(bone.name)
        if name in indices or bone.index in parents:
            raise ValueError(f"The source model repeats bone {name}.")
        indices[name] = bone.index
        parents[bone.index] = bone.parent_index
        local[bone.index] = _M(bone.local_matrix)
        bind[name] = _M(bone.world_matrix)
    del model

    # A separate source rest may contain meshes and textures. Keep just its
    # bind matrices in memory when reading the much larger motion key table.
    if motion is None:
        motion = _read_archive(path)
    choices = [clip for clip in motion.animations if take is None or clip.name == take]
    if len(choices) != 1:
        raise ValueError("Select one skeletal take with --take. Available: " + ", ".join(a.name for a in motion.animations))
    clip = choices[0]
    if not isfinite(clip.fps) or clip.fps <= 0 or clip.end_frame <= 0:
        raise ValueError("The source take has an invalid frame range or frame rate.")

    def depth(index):
        visited = set()
        while index >= 0:
            if index not in parents or index in visited:
                raise ValueError("The source bone hierarchy is invalid.")
            visited.add(index)
            index = parents[index]
        return len(visited)

    order = sorted(parents, key=depth)
    tracks = {}
    active_tracks = [track for track in clip.tracks if track.translation or track.rotation or track.scale]
    if not active_tracks:
        raise ValueError("The authored take has no active bone tracks.")
    check_motion_binding(indices.keys(), {_canonical(track.bone_name) for track in active_tracks},
                         take_name=clip.name, model_name=Path(rest_path).stem if rest_path else "")
    for track in active_tracks:
        name = _canonical(track.bone_name)
        joint = indices[name]
        if joint in tracks:
            raise ValueError(f"The source take repeats bone {name}.")
        tracks[joint] = tuple(_ordered_keys(keys) for keys in (track.translation, track.rotation, track.scale))
    defaults = {joint: local[joint].decompose() for joint in tracks}

    def pose_at(frame):
        world = {}
        for joint in order:
            matrix = local[joint]
            keys = tracks.get(joint)
            if keys is not None:
                trans, rot, scale = (_sample(keys[i], frame) for i in range(3))
                t0, q0, s0 = defaults[joint]
                t = Vector((trans.x, trans.y, trans.z)) if trans is not None else t0
                q = Quaternion((rot.w, rot.x, rot.y, rot.z)).normalized() if rot is not None else q0
                s = Vector((scale.x, scale.y, scale.z)) if scale is not None else s0
                matrix = Matrix.LocRotScale(t, q, s) if rot is not None or scale is not None else matrix.copy()
                matrix.translation = t
            parent = parents[joint]
            world[joint] = world[parent] @ matrix if parent >= 0 else matrix
        return {name: world[joint] for name, joint in indices.items()}

    return MotionSource(bind, pose_at, 0, clip.end_frame, clip.fps, _TO_UNITY)


def _load_fbx(path, *, animated):
    old = set(bpy.data.objects)
    bpy.ops.import_scene.fbx(filepath=str(path), use_anim=animated)
    loaded = set(bpy.data.objects) - old
    rigs = [obj for obj in loaded if obj.type == 'ARMATURE' and "Hips" in obj.data.bones]
    if len(rigs) != 1:
        raise ValueError(f"Expected one SIFAC performer armature in {Path(path).name}.")
    rig = rigs[0]
    bpy.context.view_layer.update()
    bind = {_canonical(bone.name): rig.matrix_world @ bone.matrix_local for bone in rig.data.bones}
    if len(bind) != len(rig.data.bones):
        raise ValueError("The FBX repeats a canonical bone name.")
    skinned = any(any(mod.type == 'ARMATURE' and mod.object == rig for mod in obj.modifiers)
                  and len(obj.vertex_groups) for obj in loaded if obj.type == 'MESH')
    return loaded, rig, bind, skinned


def _read_fbx(path, rest_path):
    _, arm, bind, skinned = _load_fbx(path, animated=True)
    scene = bpy.context.scene
    act = arm.animation_data.action if arm.animation_data else None
    if act is None:
        raise ValueError("The SIFAC motion FBX has no active animation take.")
    start, stop = act.frame_range
    fps = scene.render.fps / scene.render.fps_base

    if rest_path:
        reference, _, reference_bind, _ = _load_fbx(rest_path, animated=False)
        bind = {name: reference_bind[name] for name in bind.keys() & reference_bind.keys()}
        for obj in reference:
            bpy.data.objects.remove(obj, do_unlink=True)
    elif not skinned:
        raise ValueError("This animation-only FBX has no skin bind. Supply matching --source-rest FBX or read the original BMARC.")

    def pose_at(frame):
        scene.frame_set(frame)
        return {_canonical(bone.name): arm.matrix_world @ bone.matrix for bone in arm.pose.bones}

    # The SIFAC FBX exporter presents the original Y-up rig upright in Blender.
    to_unity = _TO_UNITY @ _Y_UP_TO_BLENDER.transposed()
    return MotionSource(bind, pose_at, start, stop, fps, to_unity)


def read_motion(path, rest_path=None, take=None):
    suffix = Path(path).suffix.lower()
    if suffix not in SUFFIXES or (rest_path and Path(rest_path).suffix.lower() != suffix):
        raise ValueError("Use a source motion and source bind in the same format (.bmarc or .fbx).")
    if suffix == ".bmarc":
        return _read_bmarc(path, rest_path, take)
    if take is not None:
        raise ValueError("--take selects a skeletal animation in a BMARC input.")
    return _read_fbx(path, rest_path)
