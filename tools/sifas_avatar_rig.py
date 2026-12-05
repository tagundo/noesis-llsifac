#!/usr/bin/env python3
"""Export the bound Avatar of a plaintext SIFAS member UnityFS as retarget rig JSON."""

from __future__ import annotations

import argparse
import json
import math
from pathlib import Path
from zlib import crc32


_TEMPLATE = Path(__file__).with_name("data") / "sifas_core_skeleton.json"
_BODY_JOINTS = {"Hips", "Hips_Position", "Head", "LeftHand", "RightHand", "LeftFoot", "RightFoot"}


def _bound_avatar(environment, avatar_name):
    avatars = [(item, item.read_typetree(check_read=True)) for item in environment.objects
               if item.type.name == "Avatar"]
    if avatar_name is not None:
        avatars = [(item, tree) for item, tree in avatars if tree["m_Name"] == avatar_name]
    if not avatars:
        raise ValueError("The member bundle has no matching Avatar.")
    if len(avatars) != 1:
        names = ", ".join(tree["m_Name"] for _, tree in avatars)
        raise ValueError(f"Choose one unambiguous Avatar with --avatar. Found {names}.")

    avatar, avatar_tree = avatars[0]
    objects = avatar.assets_file.objects
    reference = {"m_FileID": 0, "m_PathID": avatar.path_id}
    animators = [item.read_typetree(check_read=True) for item in objects.values() if item.type.name == "Animator"]
    roots = [animator["m_GameObject"] for animator in animators if animator["m_Avatar"] == reference]
    if len(roots) != 1 or roots[0]["m_FileID"] != 0:
        raise ValueError("The selected Avatar must be bound to one local member Animator.")
    game = objects.get(roots[0]["m_PathID"])
    if game is None or game.type.name != "GameObject":
        raise ValueError("The selected Animator has no member GameObject.")
    member = game.read_typetree(check_read=True)["m_Name"]
    if not member or "/" in member or not member.isprintable():
        raise ValueError("The selected Animator has an invalid member name.")
    return avatar_tree, member


def _vector(pose, field, axes):
    values = [pose[field][axis] for axis in axes]
    if not all(math.isfinite(value) for value in values):
        raise ValueError("The selected Avatar has a non-finite bind pose.")
    return values


def _rig(avatar, member):
    rig = avatar["m_Avatar"]
    skeleton = rig["m_AvatarSkeleton"]["data"]
    poses = rig["m_AvatarSkeletonPose"]["data"]["m_X"]
    ids = [value & 0xFFFFFFFF for value in skeleton["m_ID"]]
    parents = [row["m_ParentId"] for row in skeleton["m_Node"]]
    path_table = {value & 0xFFFFFFFF: path for value, path in avatar["m_TOS"]}
    if (not (len(ids) == len(poses) == len(parents) == len(set(ids)))
            or len(path_table) != len(avatar["m_TOS"]) or not set(ids) <= path_table.keys()):
        raise ValueError("The selected Avatar has inconsistent skeleton IDs, paths, or poses.")
    paths = [path_table[value] for value in ids]
    if paths.count("") != 1 or any(
        not isinstance(path, str) or crc32(path.encode("utf-8")) != value
        or (path and any(not part or not part.isprintable() for part in path.split("/")))
        for value, path in zip(ids, paths, strict=True)
    ):
        raise ValueError("The selected Avatar has invalid or ambiguous Unity paths.")
    names = [path.rsplit("/", 1)[-1] if path else member for path in paths]
    if len(names) != len(set(names)):
        raise ValueError("The selected Avatar has duplicate joint names that cannot be retargeted unambiguously.")

    bones = []
    for path, name, parent, pose in zip(paths, names, parents, poses, strict=True):
        if (not path and parent != -1) or (path and not (
            0 <= parent < len(paths) and paths[parent] == path.rpartition("/")[0]
        )):
            raise ValueError(f"The selected Avatar has an inconsistent parent for {path or member}.")
        rotation = _vector(pose, "q", "xyzw")
        position = _vector(pose, "t", "xyz")
        scale = _vector(pose, "s", "xyz")
        if math.hypot(*rotation) < 1e-8 or any(abs(axis - 1.0) > 1e-5 for axis in scale):
            raise ValueError(f"The bind pose for {path or member} cannot be represented as rotation and translation.")
        bones.append({"name": name, "parent": None if parent == -1 else names[parent], "rel_path": path,
                      "rot": rotation, "pos": position})

    names_set = set(names)
    if not _BODY_JOINTS <= names_set:
        raise ValueError("The selected Avatar is missing body joints required for SIFAS retargeting.")
    template = json.loads(_TEMPLATE.read_text(encoding="utf-8"))
    return {"member_example": member, "core": [name for name in template["core"] if name in names_set], "bones": bones}


def read_avatar_rig(model_path, *, avatar_name=None):
    """Return the selected stock member's Animator-relative rig for ``--skeleton``."""
    try:
        import UnityPy
    except ImportError as error:
        raise ValueError("Install UnityPy to read a member model bundle.") from error

    with Path(model_path).open("rb") as raw:
        if raw.read(8) != b"UnityFS\x00":
            raise ValueError("Choose a plaintext UnityFS member model bundle.")
        raw.seek(0)
        try:
            avatar, member = _bound_avatar(UnityPy.load(raw), avatar_name)
            return _rig(avatar, member)
        except (IndexError, KeyError, TypeError) as error:
            raise ValueError("The member bundle has an unreadable Avatar skeleton.") from error


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model", required=True, type=Path, help="Plaintext UnityFS member model bundle")
    parser.add_argument("--out", required=True, type=Path, help="New target rig JSON")
    parser.add_argument("--avatar", help="Exact Avatar name when the bundle contains more than one")
    args = parser.parse_args(argv)
    try:
        rig = read_avatar_rig(args.model, avatar_name=args.avatar)
        with args.out.open("x", encoding="utf-8") as output:
            json.dump(rig, output, ensure_ascii=False, allow_nan=False, indent=2)
            output.write("\n")
    except (OSError, ValueError) as error:
        parser.error(str(error))


if __name__ == "__main__":
    main()
