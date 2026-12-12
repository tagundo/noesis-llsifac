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
from sifac_scene import canonical_bone_name


SUFFIXES = {".bmarc", ".fbx"}
_TO_UNITY = Matrix.Diagonal((1, 1, -1))
_Y_UP_TO_BLENDER = Matrix.Rotation(pi / 2, 3, "X")


@dataclass(frozen=True)
class DroppedTrack:
    """An authored track whose bone the source bind lacks, skipped by --drop-unbound-tracks."""
    bone: str  # canonical name
    track: str  # authored name
    keys: tuple  # (translation, rotation, scale) key counts


@dataclass(frozen=True)
class MotionSource:
    bind: dict
    pose_at: Callable
    start: float
    stop: float
    fps: float
    to_unity: Matrix
    take: str = ""
    active_tracks: int = 0
    dropped: tuple = ()  # DroppedTrack rows, in bone-name order


def _read_archive(path):
    path = Path(path)
    return parse_bmarc(path.read_bytes(), path.stem)


def _ordered_keys(keys):
    if all(keys[i - 1][0] < keys[i][0] for i in range(1, len(keys))):
        return keys
    return sorted(dict(keys).items())


def _read_bmarc(path, rest_path, take, drop_unbound_tracks=False):
    motion = None if rest_path else _read_archive(path)
    model = _read_archive(rest_path).model if rest_path else motion.model
    if model is None or not model.bones:
        raise ValueError("Select the original SIFAC model BMARC with --source-rest for motion-only BMARC input.")
    bind, indices, parents, local = {}, {}, {}, {}
    for bone in model.bones:
        name = canonical_bone_name(bone.name)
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
    authored = {canonical_bone_name(track.bone_name) for track in active_tracks}
    unbound = set(check_motion_binding(indices.keys(), authored, take_name=clip.name,
                                       model_name=Path(rest_path).stem if rest_path else "",
                                       drop_unbound=drop_unbound_tracks))
    if unbound >= authored:
        raise ValueError("No authored track of the take binds to the source model.")
    # A dropped track names a bone the source bind does not have. The pose below is evaluated over the bind's own
    # hierarchy only (order, parents and local come from the rest model), so a dropped bone cannot be an ancestor of a
    # bound bone: no bound bone's world matrix reads a dropped track, and skipping it leaves every bound pose as is.
    dropped = {}
    for track in active_tracks:
        name = canonical_bone_name(track.bone_name)
        if name in unbound:
            if name in dropped:
                raise ValueError(f"The source take repeats bone {name}.")
            dropped[name] = DroppedTrack(name, track.bone_name,
                                         (len(track.translation), len(track.rotation), len(track.scale)))
            continue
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

    return MotionSource(bind, pose_at, 0, clip.end_frame, clip.fps, _TO_UNITY, take=clip.name,
                        active_tracks=len(active_tracks), dropped=tuple(dropped[name] for name in sorted(dropped)))


def _load_fbx(path, *, animated):
    old = set(bpy.data.objects)
    bpy.ops.import_scene.fbx(filepath=str(path), use_anim=animated)
    loaded = set(bpy.data.objects) - old
    rigs = [obj for obj in loaded if obj.type == 'ARMATURE' and "Hips" in obj.data.bones]
    if len(rigs) != 1:
        raise ValueError(f"Expected one SIFAC performer armature in {Path(path).name}.")
    rig = rigs[0]
    bpy.context.view_layer.update()
    bind = {canonical_bone_name(bone.name): rig.matrix_world @ bone.matrix_local for bone in rig.data.bones}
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
        return {canonical_bone_name(bone.name): arm.matrix_world @ bone.matrix for bone in arm.pose.bones}

    # The SIFAC FBX exporter presents the original Y-up rig upright in Blender.
    to_unity = _TO_UNITY @ _Y_UP_TO_BLENDER.transposed()
    return MotionSource(bind, pose_at, start, stop, fps, to_unity)


def read_motion(path, rest_path=None, take=None, drop_unbound_tracks=False):
    """The authored motion of a BMARC or FBX source. drop_unbound_tracks (BMARC only) skips authored tracks whose bone
    the source bind lacks instead of refusing them; MotionSource.dropped lists them."""
    suffix = Path(path).suffix.lower()
    if suffix not in SUFFIXES or (rest_path and Path(rest_path).suffix.lower() != suffix):
        raise ValueError("Use a source motion and source bind in the same format (.bmarc or .fbx).")
    if suffix == ".bmarc":
        return _read_bmarc(path, rest_path, take, drop_unbound_tracks)
    if take is not None:
        raise ValueError("--take selects a skeletal animation in a BMARC input.")
    if drop_unbound_tracks:
        raise ValueError("--drop-unbound-tracks applies to BMARC input (the FBX route binds by the FBX rig).")
    return _read_fbx(path, rest_path)
