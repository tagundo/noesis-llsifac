#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Self-tests for sifac_camera (no pytest, no real game assets required).

Run:  python3 tools/test_camera.py

Builds CameraAnim objects directly and checks the dense-track sampling: base
fallback, linear position/FOV interpolation, quaternion nlerp, frame timing,
and the JSON round-trip through convert-shaped output.
"""

import json
import math
import os
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import sifac_camera as cam
from sifac_scene import CameraAnim
from sifac_mathutil import Vec3, Quat, euler_xyz_to_mat3, mat3_row_to_quat


def _approx(a, b, eps=1e-4):
    return abs(a - b) <= eps


def test_base_fallback():
    """Empty tracks -> every frame is the base pose/fov."""
    c = CameraAnim(name="c", end_frame=3, fps=60.0,
                   base_pos=Vec3(1.0, 2.0, 3.0), base_rot=Quat(0, 0, 0, 1),
                   base_fov=37.5)
    track = cam.camera_to_track(c)
    assert track["frame_count"] == 4
    for fr in track["frames"]:
        assert fr["pos"] == [1.0, 2.0, 3.0]
        assert fr["fov"] == 37.5
        assert fr["rot"] == [0.0, 0.0, 0.0, 1.0]
    print("[ok] empty tracks fall back to the base pose/fov")


def test_linear_position_and_fov():
    """A key at frame 0 and frame 10 -> midpoint at frame 5."""
    c = CameraAnim(name="c", end_frame=10, fps=10.0)
    c.translation = [(0, Vec3(0.0, 0.0, 0.0)), (10, Vec3(10.0, 20.0, -30.0))]
    c.fov = [(0, 40.0), (10, 60.0)]
    track = cam.camera_to_track(c)
    mid = track["frames"][5]
    assert _approx(mid["pos"][0], 5.0) and _approx(mid["pos"][1], 10.0) and _approx(mid["pos"][2], -15.0)
    assert _approx(mid["fov"], 50.0)
    assert _approx(mid["t"], 0.5)            # frame 5 @ 10fps
    # ends hold exactly
    assert track["frames"][0]["pos"] == [0.0, 0.0, 0.0]
    assert track["frames"][10]["pos"] == [10.0, 20.0, -30.0]
    print("[ok] linear position + fov interpolation and frame timing")


def test_quaternion_nlerp_is_unit_and_midpoint():
    """Halfway between identity and a 90deg-Z rotation is a unit 45deg-Z quat."""
    half = math.sqrt(0.5)
    c = CameraAnim(name="c", end_frame=2, fps=2.0)
    c.rotation = [(0, Quat(0, 0, 0, 1)), (2, Quat(0, 0, half, half))]  # 0 -> 90deg about Z
    track = cam.camera_to_track(c)
    q = track["frames"][1]["rot"]
    # unit length
    assert _approx(math.sqrt(sum(v * v for v in q)), 1.0)
    # 45deg about Z: (0,0,sin22.5,cos22.5)
    assert _approx(q[0], 0.0) and _approx(q[1], 0.0)
    assert _approx(q[2], math.sin(math.radians(22.5)), 1e-3)
    assert _approx(q[3], math.cos(math.radians(22.5)), 1e-3)
    print("[ok] rotation nlerp stays unit-length and hits the 45deg midpoint")


def test_hold_past_ends():
    """Frames before the first / after the last key hold those key values."""
    c = CameraAnim(name="c", end_frame=10, fps=10.0, base_fov=99.0)
    c.translation = [(3, Vec3(5.0, 5.0, 5.0)), (7, Vec3(9.0, 9.0, 9.0))]
    track = cam.camera_to_track(c)
    assert track["frames"][0]["pos"] == [5.0, 5.0, 5.0]   # before first key
    assert track["frames"][10]["pos"] == [9.0, 9.0, 9.0]  # after last key
    print("[ok] values hold past the first/last key")


def test_json_roundtrip_and_schema():
    with tempfile.TemporaryDirectory() as d:
        c = CameraAnim(name="cam_test", end_frame=5, fps=30.0,
                       base_pos=Vec3(0, 1, 0), base_rot=Quat(0, 0, 0, 1), base_fov=45.0)
        track = cam.camera_to_track(c)
        out = os.path.join(d, "cam.json")
        Path(out).write_text(json.dumps(track), encoding="utf-8")
        got = json.loads(Path(out).read_text(encoding="utf-8"))
        assert got["format"] == "sifac-camera/1"
        assert got["up_axis"] == "y"
        assert got["fps"] == 30.0
        assert len(got["frames"]) == 6
        assert set(got["frames"][0].keys()) == {"t", "pos", "rot", "fov"}
        print("[ok] JSON schema + round-trip")


def test_fps_resample_changes_timing_not_count():
    c = CameraAnim(name="c", end_frame=4, fps=60.0)
    t60 = cam.camera_to_track(c)
    t30 = cam.camera_to_track(c, fps=30.0)
    assert t60["frame_count"] == t30["frame_count"] == 5
    assert _approx(t30["frames"][4]["t"], 4 / 30.0)
    assert _approx(t60["frames"][4]["t"], 4 / 60.0)
    print("[ok] BSCM --fps changes playback rate")


def _build_bscam_bytes():
    """A minimal valid BSCM: 3 frames, 2 translation keys, 2 fov keys, no rot."""
    import struct
    header = b"".join([
        b"BSCM",
        struct.pack("<II", 0, 0),
        b"v1\x00\x00",                       # version magic
        struct.pack("<f", 60.0),             # fps
        struct.pack("<f", 2.0),              # end_frame
        struct.pack("<iiii", 2, 0, 0, 2),    # tran, rot, scl, fov counts
        struct.pack("<fff", 0.0, 0.0, 0.0),  # base_pos
        struct.pack("<fff", 0.0, 0.0, 0.0),  # base rot (euler) -> identity quat
        struct.pack("<fff", 1.0, 1.0, 1.0),  # base scale
        struct.pack("<f", 45.0),             # base_fov
        struct.pack("<I", 0),                # padding uint
        struct.pack("<QQQQ", 116, 156, 156, 156),  # tran/rot/scl/fov offsets
    ])
    assert len(header) == 116, len(header)
    tran = (struct.pack("<IIfff", 0, 0, 0.0, 0.0, 0.0)
            + struct.pack("<IIfff", 2, 0, 2.0, 4.0, 6.0))
    fov = struct.pack("<IIfIIf", 0, 0, 40.0, 2, 0, 60.0)
    return header + tran + fov


def test_end_to_end_bscam_parse_and_convert():
    with tempfile.TemporaryDirectory() as d:
        src = os.path.join(d, "cam.bscam")
        Path(src).write_bytes(_build_bscam_bytes())
        out = os.path.join(d, "cam.json")
        cam.convert_file(bscam_path=src, out_json=out, verbose=False)
        track = json.loads(Path(out).read_text(encoding="utf-8"))
        assert track["frame_count"] == 3
        frames = track["frames"]
        assert frames[0]["pos"] == [0.0, 0.0, 0.0]
        assert frames[1]["pos"] == [1.0, 2.0, 3.0]     # midpoint of the 2 keys
        assert frames[2]["pos"] == [2.0, 4.0, 6.0]
        assert _approx(frames[1]["fov"], 50.0)         # 40 -> 60 midpoint
        # no rotation keys -> identity from the (0,0,0) euler base
        assert _approx(frames[0]["rot"][3], 1.0)
        print("[ok] end-to-end: synthetic .bscam -> parse -> dense track JSON")


def test_camera_cuts_keep_independent_channels_through_fbx():
    import struct
    from sifac_bmarc import parse_bscam
    from sifac_fbx import write_camera_fbx

    header = bytearray(_build_bscam_bytes()[:116])
    struct.pack_into("<f4i", header, 20, 4., 3, 3, 0, 3)
    struct.pack_into("<4Q", header, 84, 116, 176, 248, 248)
    root_half = math.sqrt(.5)
    translation = b"".join(struct.pack("<II3f", i, hold, x, 3., 4.)
                           for i, hold, x in ((0, 2, 2.), (2, 0, 22.), (4, 0, 42.)))
    rotation = b"".join(struct.pack("<II4f", i, hold, 0., 0., z, w)
                        for i, hold, z, w in ((0, 2, 0., 1.), (2, 0, root_half, root_half), (4, 0, 1., 0.)))
    fov = b"".join(struct.pack("<IIf", i, hold, value)
                   for i, hold, value in ((0, 0, 40.), (2, 2, 60.), (4, 0, 80.)))
    data = header + translation + rotation + fov

    with tempfile.TemporaryDirectory() as d:
        path = Path(d) / "cuts.bscam"
        path.write_bytes(data)
        out = Path(d) / "cuts.json"
        cam.convert_file(bscam_path=path, out_json=out, verbose=False)
        direct_frames = json.loads(out.read_text())["frames"]
        assert [row["pos"][0] for row in direct_frames] == [2., 2., 22., 32., 42.]
        assert [row["fov"] for row in direct_frames] == [40., 50., 60., 60., 80.]
        assert direct_frames[1]["rot"] == [0., 0., 0., 1.]

        for up in ("y", "z"):
            camera = parse_bscam(data, "cuts").camera
            assert (camera.translation_holds, camera.rotation_holds, camera.fov_holds) == ({0}, {0}, {2})
            path = Path(d) / f"{up}.fbx"
            write_camera_fbx(path, camera, up_axis=up)
            cam.convert_file(bscam_path=path, out_json=out, fps=120, verbose=False)
            frames = json.loads(out.read_text())["frames"]
            assert len(frames) == 9
            for source_index, row in enumerate(direct_frames):
                assert frames[2 * source_index] == row
            assert frames[3]["pos"] == [2., 3., 4.] and frames[3]["fov"] == 55.
            assert frames[3]["rot"] == [0., 0., 0., 1.]
            assert frames[7]["pos"] == [37., 3., 4.] and frames[7]["fov"] == 60.
            expected_angle = math.pi / 2 + 2 * math.atan2(.75 * root_half, .25 + .75 * root_half)
            assert _approx(frames[7]["rot"][2], math.sin(expected_angle / 2), 1e-6)
            assert _approx(frames[7]["rot"][3], math.cos(expected_angle / 2), 1e-6)
            assert frames[-1]["t"] == round(4 / 60, 6)
    print("[ok] BSCM cuts hold each channel independently through Y/Z FBX resampling")


def test_fbx_camera_rejects_unsupported_constant_mode():
    from sifac_fbx_encode import ParsedNode

    fields = {"KeyTime": [0, 5, 10], "KeyValueFloat": [0., 5., 10.],
              "KeyAttrFlags": [0x6002, 0x6104], "KeyAttrRefCount": [2, 1]}
    curve = ParsedNode("AnimationCurve", [], [ParsedNode(name, [values], []) for name, values in fields.items()])
    parsed = cam._fbx_curve(curve)
    assert [cam._fbx_sample(parsed, time, None) for time in (4, 5, 9, 10)] == [0., 5., 5., 10.]
    for flags in (0x6102, 0x6108):
        fields["KeyAttrFlags"][0] = flags
        try:
            cam._fbx_curve(curve)
        except ValueError as exc:
            assert "previous-value constant keys" in str(exc)
        else:
            raise AssertionError(f"Unsupported FBX camera flags accepted: {flags:#x}")
    print("[ok] FBX camera reads constant runs and rejects hold-next or cubic keys")


def test_fbx_camera_requires_matching_rotation_lane_cuts():
    from unittest.mock import patch
    from sifac_fbx import write_camera_fbx
    from sifac_fbx_encode import parse_fbx

    source = CameraAnim(name="rotation", end_frame=2, fps=60., rotation_holds={0})
    source.rotation = [(i, Quat(0., 0., math.sin(i / 4), math.cos(i / 4))) for i in range(3)]
    with tempfile.TemporaryDirectory() as d:
        path = Path(d) / "mismatched.fbx"
        write_camera_fbx(path, source)
        roots = parse_fbx(path.read_bytes())
        objects = next(node for node in roots if node.name == "Objects")
        lane = next(node for node in objects.find_all("AnimationCurve")
                    if node.find("KeyAttrFlags").props[0][0] == 0x6002)
        for field, index, delta in (("KeyAttrFlags", 0, 0x102), ("KeyTime", 1, 1)):
            values = lane.find(field).props[0]
            original = values[index]
            values[index] += delta
            with patch("sifac_fbx_encode.parse_fbx", return_value=roots):
                try:
                    cam._fbx_camera_track(path)
                except ValueError as exc:
                    assert "synchronized XYZ keys and interpolation" in str(exc)
                else:
                    raise AssertionError(f"Mismatched FBX rotation {field} accepted")
            values[index] = original
    print("[ok] FBX camera rejects inconsistent rotation times and hold masks")


def test_fbx_camera_uses_take_duration_and_fov():
    from sifac_fbx import write_camera_fbx

    q0 = mat3_row_to_quat(euler_xyz_to_mat3(Vec3(.15, .21, -.23)))
    q1 = mat3_row_to_quat(euler_xyz_to_mat3(Vec3(.33, -.4, .57)))
    with tempfile.TemporaryDirectory() as d:
        output = {}
        for up in ("y", "z"):
            source = CameraAnim(name="camera", end_frame=121, fps=30,
                                base_pos=Vec3(0, 2, 1), base_rot=q0, base_fov=52.)
            source.translation = [(0, Vec3(0, 2, 1)), (60, Vec3(4, -5, 6))]
            source.rotation = [(0, q0), (90, q1)]
            source.fov = [(0, 52.), (121, 76.)]
            path = Path(d) / f"{up}.fbx"
            out = Path(d) / f"{up}.json"
            write_camera_fbx(path, source, up_axis=up)
            cam.convert_file(path, out, fps=24, scale=2, verbose=False)
            result = json.loads(out.read_text())
            assert result["up_axis"] == "y" and result["fps"] == 24
            assert result["frame_count"] == 98
            for index, pos, fov, q in ((0, [0., 4., 2.], 52., q0),
                                       (72, [8., -10., 12.], 69.8512, q1),
                                       (97, [8., -10., 12.], 76., q1)):
                row = result["frames"][index]
                assert row["pos"] == pos and _approx(row["fov"], fov)
                assert _approx(abs(sum(a * b for a, b in zip(row["rot"], (q.x, q.y, q.z, q.w)))), 1., 2e-6)
            assert _approx(result["frames"][-1]["t"], 121 / 30, 1e-6)
            output[up] = result
        assert output["y"]["frames"][-1] == output["z"]["frames"][-1]
    print("[ok] toolkit Y/Z camera take duration, FOV, position and quaternion")


def test_fbx_camera_fractional_rate_preserves_endpoint():
    from sifac_fbx import write_camera_fbx

    with tempfile.TemporaryDirectory() as d:
        source = CameraAnim(name="camera", end_frame=121, fps=30., base_fov=42.)
        source.translation = [(0, Vec3(0, 2, 1)), (121, Vec3(121, 2, 1))]
        source.fov = [(0, 42.), (121, 60.)]
        path = Path(d) / "camera.fbx"
        write_camera_fbx(path, source)
        fps = 30000 / 1001
        track = cam._fbx_camera_track(path, fps=fps)
        assert track["fps"] == fps and track["frame_count"] == 122

        frames = track["frames"]
        assert _approx(frames[1]["t"], 1 / fps, 1e-6)
        assert _approx(frames[-2]["t"], 120 / fps, 1e-6)
        assert _approx(frames[-2]["pos"][0], 120 * 30 / fps, 1e-6)
        assert all(left["t"] < right["t"] for left, right in zip(frames, frames[1:]))
        assert _approx(frames[-1]["t"], 121 / 30, 1e-6)
        assert frames[-1]["pos"] == [121., 2., 1.] and frames[-1]["fov"] == 60.
    print("[ok] fractional FBX sample rate preserves the authored endpoint")


def test_fbx_camera_endpoint_replaces_equal_timestamp():
    from sifac_fbx import write_camera_fbx

    with tempfile.TemporaryDirectory() as d:
        source = CameraAnim(name="camera", end_frame=120, fps=30.)
        source.translation = [(0, Vec3(0, 0, 0)), (120, Vec3(12000, 0, 0))]
        source.fov = [(0, 40.), (120, 52.)]
        path = Path(d) / "camera.fbx"
        write_camera_fbx(path, source)
        for fps, count in ((30.0, 121), (30.0000001, 121), (30.0001, 122)):
            track = cam._fbx_camera_track(path, fps=fps)
            assert track["frame_count"] == count
            frames = track["frames"]
            assert all(left["t"] < right["t"] for left, right in zip(frames, frames[1:]))
            assert frames[-1]["t"] == 4.0
            assert frames[-1]["pos"] == [12000., 0., 0.] and frames[-1]["fov"] == 52.
    print("[ok] camera endpoint wins when a grid sample has the same JSON timestamp")


def test_fbx_camera_rotation_stays_continuous_across_euler_singularity():
    from sifac_fbx import write_camera_fbx

    first = mat3_row_to_quat(euler_xyz_to_mat3(Vec3(.12, math.radians(89.5), -.23)))
    middle = mat3_row_to_quat(euler_xyz_to_mat3(Vec3(.12, math.radians(90.0), -.23)))
    last = mat3_row_to_quat(euler_xyz_to_mat3(Vec3(.12, math.radians(90.5), -.23)))
    with tempfile.TemporaryDirectory() as d:
        for up in ("y", "z"):
            source = CameraAnim(name="camera", end_frame=1, fps=60., base_rot=first)
            source.rotation = [(0, first), (1, last)]
            path = Path(d) / f"{up}.fbx"
            write_camera_fbx(path, source, up_axis=up)
            track = cam._fbx_camera_track(path, fps=120)
            assert track["frame_count"] == 3
            for row, expected in zip(track["frames"], (first, middle, last)):
                actual = row["rot"]
                norm = math.sqrt(sum(value * value for value in actual))
                dot = abs(sum(a * b for a, b in zip(actual, (expected.x, expected.y, expected.z, expected.w)))) / norm
                assert math.degrees(2 * math.acos(min(1., dot))) < .001
    print("[ok] camera resampling preserves rotation through the Euler singularity")


def test_fbx_camera_static_and_bounded_parser():
    from sifac_fbx import write_camera_fbx
    from sifac_fbx_encode import parse_fbx
    import struct

    with tempfile.TemporaryDirectory() as d:
        path = Path(d) / "static.fbx"
        source = CameraAnim(name="still", end_frame=2, fps=30., base_pos=Vec3(7, -3, 2),
                            base_fov=62.)
        write_camera_fbx(path, source)
        result = cam._fbx_camera_track(path)
        assert result["fps"] == 60. and result["frame_count"] == 5
        assert all(row["pos"] == [7., -3., 2.] and row["fov"] == 62. for row in result["frames"])

        broken = bytearray(path.read_bytes())
        struct.pack_into("<I", broken, 27, 20)
        try:
            parse_fbx(bytes(broken))
        except ValueError as exc:
            assert "node bounds" in str(exc)
        else:
            raise AssertionError("out-of-range FBX end offset was accepted")

        source.translation = [(i, Vec3(i, i, i)) for i in range(65)]
        source.end_frame = 64
        write_camera_fbx(path, source)
        try:
            parse_fbx(path.read_bytes(), max_array_bytes=16)
        except ValueError as exc:
            assert "array data exceeds" in str(exc)
        else:
            raise AssertionError("FBX compression limit was ignored")
    print("[ok] static camera properties and malformed FBX bounds")


def test_output_cannot_alias_camera_input():
    from sifac_fbx import write_camera_fbx

    with tempfile.TemporaryDirectory() as d:
        root = Path(d)
        source, hardlink = root / "camera.fbx", root / "hardlink.json"
        write_camera_fbx(source, CameraAnim(name="camera", end_frame=0, fps=60))
        original = source.read_bytes()
        os.link(source, hardlink)
        targets = [source, hardlink]
        if os.name != "nt":
            symlink = root / "symlink.json"
            symlink.symlink_to(source)
            targets.append(symlink)
        for destination in targets:
            try:
                cam.convert_file(source, destination, verbose=False)
            except ValueError as exc:
                assert "different files" in str(exc)
            else:
                raise AssertionError("camera source could be overwritten")
            assert source.read_bytes() == destination.read_bytes() == original
    print("[ok] camera output rejects identical paths and file aliases")


ALL_TESTS = [
    test_base_fallback,
    test_linear_position_and_fov,
    test_quaternion_nlerp_is_unit_and_midpoint,
    test_hold_past_ends,
    test_json_roundtrip_and_schema,
    test_fps_resample_changes_timing_not_count,
    test_end_to_end_bscam_parse_and_convert,
    test_camera_cuts_keep_independent_channels_through_fbx,
    test_fbx_camera_rejects_unsupported_constant_mode,
    test_fbx_camera_requires_matching_rotation_lane_cuts,
    test_fbx_camera_uses_take_duration_and_fov,
    test_fbx_camera_fractional_rate_preserves_endpoint,
    test_fbx_camera_endpoint_replaces_equal_timestamp,
    test_fbx_camera_rotation_stays_continuous_across_euler_singularity,
    test_fbx_camera_static_and_bounded_parser,
    test_output_cannot_alias_camera_input,
]


def main():
    failures = 0
    for t in ALL_TESTS:
        try:
            t()
        except Exception as exc:  # noqa: BLE001
            failures += 1
            import traceback
            print("[FAIL] %s: %s" % (t.__name__, exc))
            traceback.print_exc()
    print("\n%d/%d tests passed" % (len(ALL_TESTS) - failures, len(ALL_TESTS)))
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
