"""Transfer shared joint directions while retaining each target bone's bind axes."""

from math import isfinite

from mathutils import Matrix, Vector


_SIDES = ("Left", "Right")
_SHOULDERS = {"LeftShoulder", "RightShoulder"}
_FINGERS = ("Thumb", "Index", "Middle", "Ring", "Pinky")
_SPINE = ("Spine", "Spine1", "Spine2", "Neck", "Head", "Head_End")
_EPSILON_SQUARED = 1e-14


def _ray(points, start, end):
    if start in points and end in points:
        return points[end] - points[start]
    return None


def _unit(vector):
    if vector is not None and isfinite(vector.length_squared) and vector.length_squared > _EPSILON_SQUARED:
        return vector.normalized()
    return None


def _frame(forward, guide):
    """Measure aim and roll with a right-handed orientation, even after reflection."""
    aim, side = _unit(forward), _unit(guide)
    if aim is None or side is None:
        return None
    side = _unit(side - aim * side.dot(aim))
    if side is None:
        return None
    return Matrix((aim, side, aim.cross(side))).transposed()


def _pelvis_frame(points):
    lateral = _ray(points, "RightUpLeg", "LeftUpLeg")
    spine = _ray(points, "Hips", "Spine")
    return _frame(lateral, spine)


def _palm_frame(points, side):
    aim = _ray(points, side + "Hand", side + "HandMiddle1")
    across = _ray(points, side + "HandPinky1", side + "HandIndex1")
    return _frame(aim, across)


def _body_guides(points):
    up = _ray(points, "Hips", "Head")
    if _unit(up) is None:
        up = _ray(points, "Hips", "Spine")
    lateral = _ray(points, "RightUpLeg", "LeftUpLeg")
    if _unit(lateral) is None:
        lateral = _ray(points, "RightShoulder", "LeftShoulder")
    return {"up": up, "lateral": lateral}


def _finger_chain(side, digit):
    return tuple(f"{side}Hand{digit}{joint}" for joint in range(1, 5))


def _segments(shared):
    # Spine2 is optional and may sit between Spine1 and Neck in only one rig.
    spine = [joint for joint in _SPINE if joint in shared]
    for parent, child in zip(spine, spine[1:]):
        yield parent, child, ("lateral", "up")
    for side in _SIDES:
        for parent, child, guides in (
            ("Shoulder", "Arm", ("up", "lateral")),
            ("Arm", "ForeArm", ("up", "lateral")),
            ("ForeArm", "Hand", (side, "up", "lateral")),
            ("UpLeg", "Leg", ("lateral", "up")),
            ("Leg", "Foot", ("lateral", "up")),
            ("Foot", "ToeBase", ("up", "lateral")),
            ("ToeBase", "ToeBase_End", ("up", "lateral")),
        ):
            yield side + parent, side + child, guides
        for digit in ("Middle", "Index", "Ring", "Pinky", "Thumb"):
            yield side + "Hand", _finger_chain(side, digit)[0], (side, "up", "lateral")
        for digit in _FINGERS:
            chain = _finger_chain(side, digit)
            for parent, child in zip(chain, chain[1:]):
                yield parent, child, (side, "lateral", "up")


def _orientation(matrix):
    # Imported armature matrices can carry scale. Retain only their rotation.
    return matrix.to_quaternion().normalized().to_matrix()


def _bind_frames(source_ray, target_ray, source_guides, target_guides):
    for a, b in zip(source_guides, target_guides):
        source, target = _frame(source_ray, a), _frame(target_ray, b)
        if source is not None and target is not None:
            return source, target
    return None, None


def pose_calibration(source_bind, target_bind, axis, *, preserve_shoulder_bind=True, stage_up=(0, 0, 1)):
    """Return a function mapping source pose matrices to shared target rotations.

    The bind and per-frame pose mappings use canonical joint names and Blender
    4×4 matrices in the respective rig's world space. `axis` maps source world
    directions into target world directions. It must be orthogonal and can
    include a reflection. Only joints present in both binds and the sampled
    pose are returned. Target-only children can follow their resolved parent's
    pose using their own bind-local transforms.

    The clavicles use animated rotation deltas on the target bind after
    aligning its facing around the stage vertical. Arm, forearm, and hand
    world orientation still use source landmarks.
    """
    change = axis.to_3x3()
    inverse = change.transposed()
    gram = inverse @ change
    if any(not isfinite(gram[i][j]) or abs(gram[i][j] - (i == j)) > 1e-5
           for i in range(3) for j in range(3)):
        raise ValueError("The source-to-target axis must be orthogonal")

    shared = source_bind.keys() & target_bind.keys()
    source_points = {name: change @ matrix.translation for name, matrix in source_bind.items()}
    target_points = {name: matrix.translation for name, matrix in target_bind.items()}
    source_rotations = {name: _orientation(source_bind[name]) for name in target_bind if name in shared}
    target_rotations = {name: _orientation(target_bind[name]) for name in source_rotations}

    # Pelvis and palm triplets measure twist directly from their landmarks.
    direct = {}
    direct_frames = {"Hips": _pelvis_frame, **{
        side + "Hand": (lambda points, side=side: _palm_frame(points, side)) for side in _SIDES
    }}
    for name, measure in direct_frames.items():
        if name in shared and measure(source_points) is not None:
            target = measure(target_points)
            if target is not None:
                direct[name] = (measure, target.transposed() @ target_rotations[name])

    source_guides = _body_guides(source_points)
    target_guides = _body_guides(target_points)
    if preserve_shoulder_bind and shared & _SHOULDERS:
        up = _unit(Vector(stage_up))
        if up is None:
            raise ValueError("The stage up axis must be a non-zero, finite vector")
        aligned = []
        for guides in (source_guides, target_guides):
            lateral = guides["lateral"]
            frame = _frame(lateral - up * lateral.dot(up), up) if lateral is not None else None
            aligned.append(frame)
        source_facing, target_facing = aligned
        if source_facing is not None and target_facing is not None:
            facing_delta = source_facing @ target_facing.transposed()
            for name in shared & _SHOULDERS:
                target_rotations[name] = facing_delta @ target_rotations[name]
    for side in _SIDES:
        for guides, points in ((source_guides, source_points), (target_guides, target_points)):
            palm = _palm_frame(points, side)
            guides[side] = palm.col[1] if palm is not None else None

    segments = {}
    for name, child, guides in _segments(shared):
        if name not in shared or name in segments or child not in shared:
            continue
        if preserve_shoulder_bind and name in _SHOULDERS:
            continue
        source, target = _bind_frames(
            _ray(source_points, name, child), _ray(target_points, name, child),
            [*(source_guides[key] for key in guides), *(change @ source_rotations[name]).col],
            [*(target_guides[key] for key in guides), *target_rotations[name].col],
        )
        if source is not None:
            segments[name] = (child, source.col[1], target.transposed() @ target_rotations[name])

    source_inverse = {name: rotation.transposed() @ inverse for name, rotation in source_rotations.items()}

    def evaluate(source_pose):
        points = {name: change @ matrix.translation for name, matrix in source_pose.items()}
        rotations = {}
        for name, target_rest in target_rotations.items():
            if name not in source_pose:
                continue
            if name in direct:
                measure, bind_axes = direct[name]
                frame = measure(points)
                if frame is not None:
                    rotations[name] = frame @ bind_axes
                    continue
            delta = change @ _orientation(source_pose[name]) @ source_inverse[name]
            if name in segments:
                child, side, bind_axes = segments[name]
                frame = _frame(_ray(points, name, child), delta @ side)
                if frame is not None:
                    rotations[name] = frame @ bind_axes
                    continue
            rotations[name] = delta @ target_rest
        return rotations

    return evaluate
