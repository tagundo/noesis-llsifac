"""Synthetic geometric-retarget checks (`blender -b --python-exit-code 1 --python this_file`)."""

from pathlib import Path
import sys
from unittest import skipIf

try:
    from mathutils import Matrix, Vector
except ImportError:
    Matrix = Vector = None

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))


def _rig(positions, rotation):
    return {name: Matrix.Translation(point) @ rotation.to_4x4() for name, point in positions.items()}


def _same_matrix(first, second):
    return max(abs(first[i][j] - second[i][j]) for i in range(3) for j in range(3)) < 2e-5


def _aim(rotations, target_bind, source_pose, axis, bone, landmark, origin=None):
    start = origin or bone
    ray = target_bind[landmark].translation - target_bind[start].translation
    observed = source_pose[landmark].translation - source_pose[start].translation
    local = target_bind[bone].to_3x3().transposed() @ ray.normalized()
    return (rotations[bone] @ local - axis @ observed.normalized()).length


@skipIf(Matrix is None, "Blender's mathutils is unavailable")
def test_geometric_pose():
    from sifac_pose_geometry import pose_calibration

    positions = {
        "Hips": (0, 0, 1), "Spine": (0, 0, 1.3), "Spine1": (0, 0, 1.55),
        "Neck": (0, 0, 1.7), "Head": (0, 0, 1.8), "Head_End": (0, 0, 2),
        "LeftUpLeg": (.19, 0, .87), "RightUpLeg": (-.19, 0, .87),
        "LeftLeg": (.2, .08, .4), "LeftFoot": (.22, 0, .08),
        "LeftToeBase": (.22, .12, .025), "LeftToeBase_End": (.22, .2, .025),
        "LeftShoulder": (.14, 0, 1.64), "LeftArm": (.4, 0, 1.65),
        "LeftForeArm": (.7, .04, 1.61), "LeftHand": (.95, .14, 1.55),
        "LeftHandMiddle1": (1.07, .18, 1.54), "LeftHandIndex1": (1.06, .155, 1.525),
        "LeftHandPinky1": (1.04, .217, 1.57), "LeftHandIndex2": (1.13, .17, 1.52),
        "LeftHandIndex3": (1.16, .18, 1.51),
    }
    moving = Matrix.Rotation(.38, 3, 'X')
    posed = {name: moving @ Vector(point) for name, point in positions.items()}
    posed["LeftHandIndex2"] += Vector((0, .01, -.05))
    posed["LeftHandIndex3"] += Vector((-.01, .015, -.07))
    destination = dict(positions, Spine2=(0, 0, 1.62), LeftArm=(.4, 0, 1.54), LeftForeArm=(.65, .012, 1.37),
                       LeftHand=(.86, .04, 1.28), LeftHandMiddle1=(.95, .1, 1.21),
                       LeftHandIndex1=(.97, .08, 1.205), LeftHandPinky1=(.92, .12, 1.22),
                       LeftHandIndex2=(1.012, .1, 1.18), LeftHandIndex3=(1.028, .11, 1.16),
                       LeftLeg=(.19, -.075, .36))
    source_rotation = Matrix.Rotation(.53, 3, 'Y')
    target_rotation = Matrix.Rotation(-.83, 3, 'Z')
    source = _rig(positions, source_rotation)
    target = _rig(destination, target_rotation)
    pose = _rig(posed, moving @ source_rotation)
    axis = Matrix.Rotation(.27, 3, 'Z') @ Matrix.Diagonal(Vector((-1, 1, 1)))
    result = pose_calibration(source, target, axis)(pose)
    assert "Spine2" not in result
    for joint, child in [
        ("Spine1", "Neck"), ("Neck", "Head"), ("Head", "Head_End"),
        ("LeftArm", "LeftForeArm"), ("LeftForeArm", "LeftHand"),
        ("LeftHand", "LeftHandMiddle1"), ("LeftHandIndex1", "LeftHandIndex2"),
        ("LeftHandIndex2", "LeftHandIndex3"), ("LeftUpLeg", "LeftLeg"), ("LeftLeg", "LeftFoot"),
        ("LeftFoot", "LeftToeBase"), ("LeftToeBase", "LeftToeBase_End"),
    ]:
        assert _aim(result, target, pose, axis, joint, child) < 2e-5, joint
    assert _aim(result, target, pose, axis, "Hips", "LeftUpLeg", "RightUpLeg") < 2e-5

    uncorrected = pose_calibration(source, target, axis, preserve_shoulder_bind=False)(pose)
    assert _aim(uncorrected, target, pose, axis, "LeftShoulder", "LeftArm") < 2e-5
    shoulder = result["LeftShoulder"]
    facing = axis @ Matrix.Diagonal(Vector((1, -1, 1)))
    assert _same_matrix(shoulder, axis @ moving @ axis.transposed() @ facing @ target_rotation)
    assert not _same_matrix(shoulder, uncorrected["LeftShoulder"])
    for name in ("LeftArm", "LeftForeArm", "LeftHand"):
        assert _same_matrix(result[name], uncorrected[name])

    def palm_across(rig):
        hand = rig["LeftHand"].translation
        forward = (rig["LeftHandMiddle1"].translation - hand).normalized()
        span = rig["LeftHandIndex1"].translation - rig["LeftHandPinky1"].translation
        return (span - forward * forward.dot(span)).normalized()

    local_across = target["LeftHand"].to_3x3().transposed() @ palm_across(target)
    assert (result["LeftHand"] @ local_across - axis @ palm_across(pose)).length < 2e-5
    for value in result.values():
        assert abs(value.determinant() - 1) < 2e-5
        assert _same_matrix(value.transposed() @ value, Matrix.Identity(3))

    # Changing both coordinate systems, including unrelated translations,
    # must only express the same target result in its new coordinate system.
    src_space = Matrix.Rotation(.91, 4, 'Y')
    dst_space = Matrix.Rotation(-.57, 4, 'X')
    src_space.translation = (2.1, -.4, .2)
    dst_space.translation = (-.6, 1.7, 2.5)
    new_axis = dst_space.to_3x3() @ axis @ src_space.to_3x3().transposed()
    in_other_space = pose_calibration({n: src_space @ m for n, m in source.items()},
                                      {n: dst_space @ m for n, m in target.items()}, new_axis,
                                      stage_up=dst_space.to_3x3() @ Vector((0, 0, 1)))
    other = in_other_space({n: src_space @ m for n, m in pose.items()})
    for name, rotation in result.items():
        assert _same_matrix(other[name], dst_space.to_3x3() @ rotation), name


@skipIf(Matrix is None, "Blender's mathutils is unavailable")
def test_incomplete_rigs():
    from sifac_pose_geometry import pose_calibration

    source = _rig({"Head": (0, 0, 1), "LeftHand": (1, 0, 1), "LeftHandIndex1": (2, 0, 1)},
                  Matrix.Identity(3))
    target = _rig({"Head": (0, 0, 2), "LeftHand": (1, 0, 2), "LeftHandIndex1": (1, 1, 2)},
                  Matrix.Rotation(.37, 3, 'X'))
    turn = Matrix.Rotation(.81, 4, 'Z')
    axis = Matrix.Diagonal(Vector((-1, 1, 1)))
    pose = {name: turn @ matrix for name, matrix in source.items()}
    evaluate = pose_calibration(source, target, axis)
    assert _aim(evaluate(pose), target, pose, axis, "LeftHand", "LeftHandIndex1") < 2e-5

    # A terminal head and a wrist whose only pointing landmark is absent
    # use the conjugated rotation delta around the calibrated target bind.
    pose.pop("LeftHandIndex1")
    result = evaluate(pose)
    assert set(result) == {"Head", "LeftHand"}
    for name in result:
        expected = axis @ turn.to_3x3() @ axis.transposed() @ target[name].to_3x3()
        assert _same_matrix(result[name], expected)


if __name__ == "__main__":
    if Matrix is None:
        print("Pose geometry checks require Blender's mathutils.")
    else:
        test_geometric_pose()
        test_incomplete_rigs()
        print("Pose geometry checks passed.")
