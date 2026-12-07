#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Self-tests for the SIFAC converter (no pytest, no real game assets required).

Run:  python3 tools/tests/test_convert.py

Validates the pieces we can verify in isolation:
  * math round-trips (euler<->matrix, quaternion, inverse),
  * PNG encode/decode,
  * raw + BC1 texture decode,
  * the from-scratch binary-FBX encoder, round-tripped through its own reader,
  * and the full scene->FBX builder on a tiny hand-built model + animation,
    re-parsing the FBX to confirm the object graph and the geometry survive.
"""

import math
import os
import struct
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import sifac_bcn as bcn
import sifac_fbx
import sifac_fbx_encode as fbxenc
import sifac_mathutil as mu
import sifac_png as png
from sifac_scene import (AnimTrack, Animation, Bone, Material, MorphTarget,
                         Model, SubMesh)

_FAILS = []


def check(cond, msg):
    if cond:
        print(f"  ok  {msg}")
    else:
        print(f"FAIL  {msg}")
        _FAILS.append(msg)


def approx(a, b, eps=1e-3):
    return abs(a - b) <= eps


# --------------------------------------------------------------------------- #

def test_math():
    print("math:")
    # Euler -> matrix -> Euler round-trip across a spread of angles.
    worst = 0.0
    for ax in (-120, -30, 0, 25, 80):
        for ay in (-75, -10, 15, 60):
            for az in (-150, -45, 5, 95):
                e = mu.Vec3(math.radians(ax), math.radians(ay), math.radians(az))
                m = mu.euler_xyz_to_mat3(e)
                back = mu.mat3_to_euler_xyz(m)
                m2 = mu.euler_xyz_to_mat3(mu.Vec3(math.radians(back.x),
                                                  math.radians(back.y),
                                                  math.radians(back.z)))
                for i in range(3):
                    for j in range(3):
                        worst = max(worst, abs(m[i][j] - m2[i][j]))
    check(worst < 1e-5, f"euler<->matrix round-trip (worst {worst:.2e})")

    # Quaternion -> matrix -> quaternion (via euler) stays a rotation.
    q = mu.Quat(0.1, -0.2, 0.3, 0.9).normalized()
    e = mu.quat_to_euler_xyz(q)
    m = mu.euler_xyz_to_mat3(mu.Vec3(math.radians(e.x), math.radians(e.y),
                                     math.radians(e.z)))
    q2 = mu.mat3_row_to_quat(m)
    # q and q2 may differ by sign; compare |dot| ~ 1.
    dot = abs(q.x * q2.x + q.y * q2.y + q.z * q2.z + q.w * q2.w)
    check(approx(dot, 1.0, 1e-4), f"quat->euler->quat preserves rotation (dot {dot:.5f})")

    # 4x4 inverse.
    t = mu.Mat4.from_trs_noesis(mu.Vec3(3, -2, 5),
                                mu.Vec3(0.3, -0.5, 1.1),
                                mu.Vec3(1, 1, 1))
    inv = t.inverse()
    prod = t * inv
    err = max(abs(prod.m[i][j] - (1.0 if i == j else 0.0))
              for i in range(4) for j in range(4))
    check(err < 1e-5, f"Mat4 inverse (identity error {err:.2e})")

    # Hierarchy compose then transform a point.
    parent = mu.Mat4.translation(mu.Vec3(10, 0, 0))
    child = mu.Mat4.translation(mu.Vec3(0, 5, 0))
    world = child * parent
    p = world.transform_point(mu.Vec3(0, 0, 0))
    check(approx(p.x, 10) and approx(p.y, 5),
          f"hierarchy compose places child at (10,5,0) -> ({p.x:.1f},{p.y:.1f})")


def test_png():
    print("png:")
    w, h = 7, 5
    buf = bytearray()
    for i in range(w * h):
        buf += bytes((i * 3 % 256, i * 5 % 256, i * 7 % 256, (i * 11) % 256))
    data = png.encode_png(bytes(buf), w, h, 4)
    info = png.read_png_info(data)
    check(info == (w, h, 8, 6), f"PNG header {info}")
    ww, hh, ch, out = png.decode_png(data)
    check((ww, hh, ch) == (w, h, 4) and out == bytes(buf),
          "PNG encode/decode round-trip is lossless")


def test_bcn():
    print("bcn:")
    # Raw BGRA -> RGBA channel swap.
    src = bytes((10, 20, 30, 40))            # b,g,r,a
    out = bcn.decode_raw(src, 1, 1, "b8g8r8a8")
    check(out == bytes((30, 20, 10, 40)), "raw b8g8r8a8 swizzles to RGBA")

    # BC1 block, single colour c0==c1 (so palette[0] is that colour).
    # 565 for pure red = 0xF800.
    block = struct.pack("<HH", 0xF800, 0xF800) + struct.pack("<I", 0)
    rgba = bcn.decode_bc1(block, 4, 4)
    r, g, b, a = rgba[0], rgba[1], rgba[2], rgba[3]
    check(r > 240 and g < 16 and b < 16 and a == 255,
          f"BC1 decodes pure red ({r},{g},{b})")


def test_fbx_encoder():
    print("fbx encoder:")
    root = fbxenc.FBXNode("Objects")
    geo = root.child("Geometry")
    geo.prop_i64(123)
    geo.prop("Cube\x00\x01Geometry")
    geo.prop("Mesh")
    verts = [float(i) * 0.5 for i in range(300)]   # > threshold -> zlib path
    geo.child("Vertices").prop_f64_array(verts)
    geo.child("PolygonVertexIndex").prop_i32_array([0, 1, ~2])
    small = root.child("Small")
    small.prop_i32(7); small.prop("hello"); small.prop_f64(3.5)

    data = fbxenc.encode_fbx([root])
    check(data[:21] == b"Kaydara FBX Binary  \x00", "FBX header magic present")
    check(data[-16:] == fbxenc._FOOT_MAGIC, "FBX footer magic present")

    parsed = fbxenc.parse_fbx(data)
    check(len(parsed) == 1 and parsed[0].name == "Objects", "root parses back")
    pgeo = parsed[0].find("Geometry")
    check(pgeo is not None, "Geometry node found")
    check(pgeo.props[0] == 123, "i64 property round-trips")
    check(pgeo.props[1] == "Cube\x00\x01Geometry", "object name string round-trips")
    pv = pgeo.find("Vertices")
    check(pv is not None and len(pv.props[0]) == 300
          and approx(pv.props[0][299], verts[299]),
          "compressed f64 array round-trips")
    ppi = pgeo.find("PolygonVertexIndex")
    check(ppi.props[0] == [0, 1, -3], "i32 array (with ~index) round-trips")
    psmall = parsed[0].find("Small")
    check(psmall.props == [7, "hello", 3.5], "mixed small props round-trip")


def _toy_model() -> Model:
    """Two-bone skeleton, one skinned quad (two triangles), a material, a morph."""
    root = Bone(0, "Root", None, mu.Mat4.identity())
    child = Bone(1, "Bone1", "Root", mu.Mat4.translation(mu.Vec3(0, 1, 0)))
    bones = [root, child]
    # Resolve world matrices the way the parser does.
    root.parent_index = -1; root.world_matrix = root.local_matrix
    child.parent_index = 0
    child.world_matrix = child.local_matrix * root.world_matrix

    mat = Material("Skin", diffuse_tex="face")
    sub = SubMesh("quad", "Skin")
    sub.positions = [mu.Vec3(0, 0, 0), mu.Vec3(1, 0, 0),
                     mu.Vec3(1, 1, 0), mu.Vec3(0, 1, 0)]
    sub.normals = [mu.Vec3(0, 0, 1)] * 4
    sub.uvs = [(0, 0), (1, 0), (1, 1), (0, 1)]
    sub.colors = [(255, 255, 255, 255)] * 4
    sub.triangles = [(0, 1, 2), (0, 2, 3)]
    sub.skin = [[(0, 1.0)], [(0, 0.5), (1, 0.5)],
                [(1, 1.0)], [(0, 0.5), (1, 0.5)]]
    sub.morphs = [MorphTarget("smile",
                              position_deltas=[mu.Vec3(0, 0, 0), mu.Vec3(0, 0, 0),
                                               mu.Vec3(0.1, 0, 0), mu.Vec3(0, 0.1, 0)],
                              normal_deltas=[mu.Vec3(0, 0, 0)] * 4)]
    m = Model("toy", bones=bones, materials=[mat], submeshes=[sub])
    m.referenced_textures = ["face"]
    return m


def _toy_anim() -> Animation:
    anim = Animation("wave", end_frame=2, fps=30.0)
    tr = AnimTrack("Bone1")
    tr.rotation = [(0, mu.Quat(0, 0, 0, 1)),
                   (1, mu.Quat(0, 0, 0.2588, 0.9659)),
                   (2, mu.Quat(0, 0, 0.5, 0.866))]
    tr.translation = [(0, mu.Vec3(0, 1, 0)), (2, mu.Vec3(0, 1.5, 0))]
    anim.tracks.append(tr)
    return anim


def test_builder():
    print("fbx builder:")
    model = _toy_model()
    anim = _toy_anim()
    with tempfile.TemporaryDirectory() as td:
        out = Path(td) / "toy.fbx"
        sifac_fbx.write_model_fbx(out, model, [anim], scale=1.0,
                                  include_morphs=True)
        check(out.exists() and out.stat().st_size > 0, "model FBX written")
        data = out.read_bytes()
        roots = fbxenc.parse_fbx(data)
        names = {r.name for r in roots}
        check({"FBXHeaderExtension", "GlobalSettings", "Definitions",
               "Objects", "Connections"} <= names,
              "all required top-level sections present")
        objs = next(r for r in roots if r.name == "Objects")
        models = objs.find_all("Model")
        limb = [m for m in models if m.props[2] == "LimbNode"]
        mesh = [m for m in models if m.props[2] == "Mesh"]
        check(len(limb) == 2, f"two LimbNode bones ({len(limb)})")
        check(len(mesh) == 1, f"one Mesh model ({len(mesh)})")
        geos = objs.find_all("Geometry")
        gmesh = [g for g in geos if g.props[2] == "Mesh"]
        check(len(gmesh) == 1, "one mesh Geometry")
        verts = gmesh[0].find("Vertices").props[0]
        check(len(verts) == 12, f"4 control points -> 12 doubles ({len(verts)})")
        deformers = objs.find_all("Deformer")
        kinds = [d.props[2] for d in deformers]
        check("Skin" in kinds, "Skin deformer present")
        check("Cluster" in kinds, "Cluster sub-deformer present")
        check("BlendShape" in kinds, "BlendShape deformer present")
        check(len(objs.find_all("AnimationStack")) == 1, "one AnimationStack")
        check(len(objs.find_all("AnimationLayer")) == 1, "one AnimationLayer")
        check(len(objs.find_all("AnimationCurveNode")) >= 2,
              "animation curve nodes present")
        check(len(objs.find_all("AnimationCurve")) >= 6,
              "animation curves present (>=6 for T+R channels)")
        conns = next(r for r in roots if r.name == "Connections")
        check(len(conns.find_all("C")) > 0, "connections present")

        # A cluster's TransformLink should equal Bone1's world bind matrix.
        clusters = [d for d in deformers if d.props[2] == "Cluster"]
        link_ok = False
        b1_world = model.bones[1].world_matrix.fbx_array()
        for c in clusters:
            tl = c.find("TransformLink")
            if tl and all(approx(tl.props[0][i], b1_world[i], 1e-4)
                          for i in range(16)):
                link_ok = True
        check(link_ok, "a cluster TransformLink matches Bone1 bind world matrix")

        # Blender reconstructs each mesh bind as TransformLink · Transform and
        # assumes it's the same for every cluster — it must be identity, or the
        # mesh scatters into a blob.  (Regression guard for the skin fix.)
        def _m4(arr):  # column-major flat -> [row][col]
            return [[arr[c * 4 + r] for c in range(4)] for r in range(4)]
        def _mul(a, b):
            return [[sum(a[r][k] * b[k][c] for k in range(4)) for c in range(4)]
                    for r in range(4)]
        bind_identity = True
        for c in clusters:
            tl = c.find("TransformLink").props[0]
            tx = c.find("Transform").props[0]
            prod = _mul(_m4(tl), _m4(tx))   # column-vector: TL · Transform
            for r in range(4):
                for cc in range(4):
                    if not approx(prod[r][cc], 1.0 if r == cc else 0.0, 1e-4):
                        bind_identity = False
        check(bind_identity,
              "every cluster: TransformLink · Transform == identity")

        # BindPose is required for Blender to place bones at their rest world.
        poses = objs.find_all("Pose")
        bindposes = [p for p in poses if p.props[2] == "BindPose"]
        check(len(bindposes) == 1, "one BindPose present")
        if bindposes:
            check(len(bindposes[0].find_all("PoseNode")) >= len(model.bones),
                  "BindPose lists every bone")

        # Units: metres declared as 100 cm/unit so importers don't shrink ×100.
        gs = next(r for r in roots if r.name == "GlobalSettings")
        usf = None
        for p in gs.find("Properties70").children:
            if p.props and p.props[0] == "UnitScaleFactor":
                usf = p.props[-1]
        check(usf == 100.0, f"UnitScaleFactor is 100 ({usf})")


def test_fbx_authored_bone_alias():
    print("fbx authored bone alias:")
    model = _toy_model()
    animation = _toy_anim()
    model.bones[1].name = "Umi_model_mof_root"
    track = animation.tracks[0]
    track.bone_name = "Umi_mode_mof_root"
    with tempfile.TemporaryDirectory() as directory:
        output = Path(directory) / "umi.fbx"
        sifac_fbx.write_model_fbx(output, model, [animation])
        roots = fbxenc.parse_fbx(output.read_bytes())
        objects = next(root for root in roots if root.name == "Objects")
        bone, = [item for item in objects.find_all("Model")
                 if item.props[1].startswith("Umi_model_mof_root\0")]
        connections = next(root for root in roots if root.name == "Connections")
        channels = {item.props[3] for item in connections.find_all("C")
                    if item.props[0] == "OP" and item.props[2] == bone.props[0]}
        check(channels == {"Lcl Translation", "Lcl Rotation"},
              "authored spelling binds its curves to the original FBX bone")
        check(track.bone_name == "Umi_mode_mof_root", "source track spelling stays intact")

        animation.tracks.append(AnimTrack("Umi_model_mof_root", rotation=track.rotation))
        try:
            sifac_fbx.write_model_fbx(output, model, [animation])
        except ValueError as exc:
            rejected = "repeats bone Umi_model_mof_root" in str(exc)
        else:
            rejected = False
        check(rejected, "two authored names cannot generate two curves for one FBX bone")


def test_fbx_matrix_layout():
    """fbx_array must put translation at flat indices 12,13,14 (column-major,
    column-vector) — the layout Blender/Maya/Unity expect.  A regression here
    transposes every bind matrix and collapses skinned meshes onto the origin."""
    print("fbx matrix layout:")
    m = mu.Mat4.identity()
    m.m[3][0], m.m[3][1], m.m[3][2] = 3.0, 5.0, 7.0   # row-vector translation
    arr = m.fbx_array()
    check((arr[12], arr[13], arr[14]) == (3.0, 5.0, 7.0),
          f"translation at indices 12,13,14 ({arr[12:15]})")
    check(arr[3] == 0.0 and arr[7] == 0.0 and arr[11] == 0.0,
          "no translation leaking into indices 3,7,11 (transpose guard)")


def _geo_bbox(roots):
    objs = next(r for r in roots if r.name == "Objects")
    mn = [1e9] * 3
    mx = [-1e9] * 3
    for g in objs.find_all("Geometry"):
        if str(g.props[2]).find("Mesh") < 0:
            continue
        v = g.find("Vertices")
        if not v:
            continue
        arr = list(v.props[0])
        for k in range(0, len(arr), 3):
            for i in range(3):
                mn[i] = min(mn[i], arr[k + i])
                mx[i] = max(mx[i], arr[k + i])
    return [mx[i] - mn[i] for i in range(3)]


def _up_axis_value(roots):
    gs = next(r for r in roots if r.name == "GlobalSettings")
    for p in gs.find("Properties70").children:
        if p.props and p.props[0] == "UpAxis":
            return p.props[-1]
    return None


def test_up_axis():
    """--up-axis y keeps the SIFAS Y-up convention; z rotates the whole scene to
    Z-up (UpAxis=2 and the geometry's tall axis swaps Y<->Z)."""
    print("up axis:")
    with tempfile.TemporaryDirectory() as td:
        ya = Path(td) / "y.fbx"
        za = Path(td) / "z.fbx"
        sifac_fbx.write_model_fbx(ya, _toy_model(), [_toy_anim()], up_axis="y")
        sifac_fbx.write_model_fbx(za, _toy_model(), [_toy_anim()], up_axis="z")
        ry = fbxenc.parse_fbx(ya.read_bytes())
        rz = fbxenc.parse_fbx(za.read_bytes())
        check(_up_axis_value(ry) == 1, "y mode declares UpAxis=Y (1) like SIFAS")
        check(_up_axis_value(rz) == 2, "z mode declares UpAxis=Z (2)")
        by, bz = _geo_bbox(ry), _geo_bbox(rz)
        # +90° about X swaps the Y and Z extents; X is unchanged.
        check(approx(by[0], bz[0], 1e-5), "X extent unchanged by rotation")
        check(approx(by[1], bz[2], 1e-5) and approx(by[2], bz[1], 1e-5),
              "z mode swaps the Y and Z extents (geometry rotated +90X)")


def _make_btx(width, height, pixels_bgra):
    """Build a minimal raw-BGRA (texFormat 0x00) .btx for the decoder test."""
    buf = bytearray(0x40)
    buf[0:4] = b"btx\x00"
    struct.pack_into("<H", buf, 0x08, width)
    struct.pack_into("<H", buf, 0x0A, height)
    buf[0x10] = 0x00            # texFormat raw BGRA
    buf[0x12] = 1               # mipCount
    struct.pack_into("<I", buf, 0x18, 0x40)   # dataOff
    struct.pack_into("<I", buf, 0x24, 0x30)   # name offset
    buf[0x30:0x35] = b"test\x00"
    for b, g, r, a in pixels_bgra:
        buf += bytes((b, g, r, a))
    return bytes(buf)


def test_texture_pipeline():
    print("texture pipeline:")
    import sifac_convert
    pix = [(10, 20, 30, 255), (40, 50, 60, 200),
           (70, 80, 90, 128), (100, 110, 120, 64)]
    data = _make_btx(2, 2, pix)
    with tempfile.TemporaryDirectory() as td:
        src = Path(td) / "test.btx"
        src.write_bytes(data)
        out = Path(td) / "test.png"
        res = sifac_convert.convert_texture_job(str(src), str(out))
        check(res.ok and out.exists(), "btx -> png job succeeds")
        w, h, ch, raw = png.decode_png(out.read_bytes())
        check((w, h, ch) == (2, 2, 4), f"png is 2x2 RGBA ({w}x{h}x{ch})")
        # Pixel 0: BGRA (10,20,30,255) -> RGBA (30,20,10,255)
        check(tuple(raw[0:4]) == (30, 20, 10, 255),
              f"pixel 0 swizzled correctly ({tuple(raw[0:4])})")


def test_camera():
    print("camera:")
    from sifac_scene import CameraAnim
    cam = CameraAnim("cam", end_frame=3, fps=30.0,
                     base_pos=mu.Vec3(0, 1, -5), base_fov=50.0)
    cam.translation = [(0, mu.Vec3(0, 1, -5)), (3, mu.Vec3(1, 1, -4))]
    cam.rotation = [(0, mu.Quat(0, 0, 0, 1)), (3, mu.Quat(0, 0.1, 0, 0.99))]
    cam.fov = [(0, 50.0), (3, 35.0)]
    with tempfile.TemporaryDirectory() as td:
        out = Path(td) / "cam.fbx"
        sifac_fbx.write_camera_fbx(out, cam)
        roots = fbxenc.parse_fbx(out.read_bytes())
        objs = next(r for r in roots if r.name == "Objects")
        attrs = objs.find_all("NodeAttribute")
        check(any(a.props[2] == "Camera" for a in attrs), "Camera node attribute")
        models = objs.find_all("Model")
        check(any(m.props[2] == "Camera" for m in models), "Camera model")
        check(len(objs.find_all("AnimationStack")) == 1, "camera has an AnimationStack")


def test_bscam_parse_truncated():
    """A real .bscam ends right after the last fov key's value, omitting the two
    trailing tangent floats.  The parser must not read off the end of the buffer
    (regression for the 'unpack_from requires ... 4 bytes at offset EOF' crash)."""
    print("bscam parse (truncated tail):")
    import struct
    import sifac_bmarc
    hdr = b"".join((
        b"BSCM", struct.pack("<II", 0, 0), b"\x00\x00\x00\x00",
        struct.pack("<f", 30.0), struct.pack("<f", 10.0),   # fps, end_frame
        struct.pack("<iiii", 1, 1, 0, 1),                   # tran/rot/scl/fov
        struct.pack("<fff", 0, 0, 0), struct.pack("<fff", 0, 0, 0),
        struct.pack("<fff", 1, 1, 1), struct.pack("<f", 45.0),
        struct.pack("<I", 0),
        struct.pack("<QQQQ", 116, 136, 0, 160)))            # offsets
    check(len(hdr) == 116, f"bscam header is 116 bytes ({len(hdr)})")
    tran = struct.pack("<IIfff", 0, 0, 1.0, 2.0, 3.0)       # 20 bytes
    rot = struct.pack("<IIffff", 0, 0, 0.0, 0.0, 0.0, 1.0)  # 24 bytes
    fov = struct.pack("<IIff", 0, 0, 45.0, 0.0)             # 16 bytes: 1 tangent
    data = hdr + tran + rot + fov                            # final key truncated
    try:
        parsed = sifac_bmarc.parse_bscam(data, "cam")
        ok = True
    except Exception as exc:  # pragma: no cover
        ok = False
        print("   parse raised:", exc)
    check(ok, "truncated .bscam parses without overrunning the buffer")
    if ok:
        cam = parsed.camera
        check(len(cam.translation) == 1 and len(cam.rotation) == 1
              and len(cam.fov) == 1, "all keyframes recovered")
        check(approx(cam.fov[0][1], 45.0, 1e-4), "fov value read correctly")


def test_planner():
    print("planner:")
    import sifac_convert
    with tempfile.TemporaryDirectory() as td:
        d = Path(td) / "live_0001"
        d.mkdir(parents=True)
        for fn in ("mod_chara01.bmarc", "mot_dance_chara01.bmarc",
                   "mot_dance_chara02.bmarc", "mod_chara02.bmarc",
                   "camera.bscam", "face.btx"):
            (d / fn).write_bytes(b"\x00")
        cfg = sifac_convert.ConvertConfig(input_dir=Path(td), output_dir=Path(td) / "out",
                                          preset="all")
        plan = sifac_convert.Converter(cfg).plan()
        check(len(plan.model_jobs) == 2, f"two model jobs ({len(plan.model_jobs)})")
        check(len(plan.motion_jobs) == 2, f"two motion jobs ({len(plan.motion_jobs)})")
        check(len(plan.camera_jobs) == 1, f"one camera job ({len(plan.camera_jobs)})")
        check(len(plan.texture_jobs) == 1, f"one texture job ({len(plan.texture_jobs)})")
        # mot_dance_chara01 should pair with mod_chara01 (shared 'chara01').
        pairing = {Path(mo).name: (Path(md).name if md else None)
                   for mo, md, *_ in plan.motion_jobs}
        check(pairing.get("mot_dance_chara01.bmarc") == "mod_chara01.bmarc",
              f"motion paired to matching model by name ({pairing})")


def test_anim_retarget():
    """The .anim writer + skeleton table + Unity path hashing, no bpy needed."""
    print("anim retarget:")
    import zlib
    import sifac_anim_retarget as ar

    # bundled skeleton loads and the core set is the shared SIFAC/SIFAS bones.
    tbl, relpath, core, member = ar.load_skeleton()
    check(len(tbl) > 100, f"skeleton has all bones ({len(tbl)})")
    check("Hips" in core and "Spine" in core, "core contains body bones")
    check("Spine2" not in core, "SIFAS-only Spine2 excluded from retarget set")
    check(relpath["Hips"].endswith("Hips_Position/Hips"),
          f"Hips relative path ({relpath['Hips']})")

    # Unity binding path hash is the standard CRC32 of the path string.
    p = "ch0006_co0040_member/Reference/Move/Hips_Position/Hips"
    check((zlib.crc32(p.encode()) & 0xffffffff) == 3386150484,
          "crc32 path hash matches Unity")

    # Sign-continuity flips neighbours onto the same hemisphere.
    seq = [(0, 0, 0, 1), (0, 0, 0, -1), (0, 0, 0, 1)]
    ar._ensure_sign_continuity(seq)
    check(seq[1] == (0, 0, 0, 1) and seq[2] == (0, 0, 0, 1),
          "quaternion sign continuity")

    # Finite-difference tangents: a linear ramp has constant unit slope.
    times = [0.0, 1.0, 2.0]
    vals = [(0.0,), (1.0,), (2.0,)]
    tin, tout = ar._finite_diff_tangents(times, vals)
    check(all(approx(tin[i][0], 1.0) for i in range(3)),
          "finite-difference tangents on a linear ramp")

    # Write a tiny clip and parse the structure back.
    with tempfile.TemporaryDirectory() as td:
        out = Path(td) / "tiny.anim"
        t = [0.0, 1 / 60, 2 / 60]
        rot = [("root/Hips", [(0, 0, 0, 1), (0, 0, 0.01, 0.9999), (0, 0, 0.02, 0.9998)]),
               ("root/Hips/Spine", [(0, 0, 0, 1)] * 3)]
        pos = [("root/Hips", [(0, 1.0, 0), (0, 1.01, 0), (0, 1.02, 0)])]
        ar.write_anim(out, "tiny", t, rot, pos, fps=60)
        text = out.read_text()
        check("AnimationClip:" in text and "m_RotationCurves:" in text,
              "written .anim has clip + rotation section")
        check(text.count("  - curve:") == 3, "wrote 2 rotation + 1 position curve")
        # every curve must have a matching binding (rot=2, pos=1)
        hsp = zlib.crc32(b"root/Hips/Spine") & 0xffffffff
        check(("path: %d" % hsp) in text and "attribute: 2" in text,
              "rotation binding present with crc32 hash")
        hhip = zlib.crc32(b"root/Hips") & 0xffffffff
        check(text.count("path: %d" % hhip) == 2,
              "Hips has both rotation and position bindings")
        check("m_SampleRate: 60" in text, "sample rate metadata")


def test_anim_twist_bones():
    """Roll/twist bones take a fixed fraction of the driver bone's X-twist."""
    print("anim twist bones:")
    import math
    import sifac_anim_retarget as ar

    # _twist_about_x recovers the signed rotation angle about +X.
    for deg in (-90.0, -30.0, 0.0, 45.0, 120.0):
        a = math.radians(deg)
        q = (math.sin(a / 2), 0.0, 0.0, math.cos(a / 2))
        check(approx(math.degrees(ar._twist_about_x(q)), deg, 1e-4),
              f"twist_about_x recovers {deg:g} deg")

    # A pure 80 deg twist on the driver -> half (40 deg) on ForeArmRoll (+0.5)
    # and minus half (-40 deg) on ArmRoll (-0.5), about X, rest = identity.
    a = math.radians(80.0)
    drv = [(math.sin(a / 2), 0.0, 0.0, math.cos(a / 2))]
    rot_seq = {"RightHand": drv, "RightArm": drv,
               "LeftHand": drv, "LeftArm": drv}
    tbl, _relpath, _core, _m = ar.load_skeleton()
    rest_drivers = {driver: [tbl[driver][1]] for driver in rot_seq}
    for roll, values in ar._twist_curves(rest_drivers, lambda n: n, tbl):
        check(all(approx(a, b, 1e-6) for a, b in zip(values[0], tbl[roll][1])),
              f"neutral driver keeps the {roll} bind rotation")
    for driver in rot_seq:
        parent, _, position = tbl[driver]
        tbl[driver] = parent, (0, 0, 0, 1), position
    curves = ar._twist_curves(rot_seq, lambda n: n, tbl)
    got = {p: v[0] for p, v in curves}
    check("RightForeArmRoll" in got and "RightArmRoll" in got,
          "roll curves emitted for both arm and forearm")
    fa = ar._twist_about_x(got["RightForeArmRoll"])
    ar_ = ar._twist_about_x(got["RightArmRoll"])
    check(approx(math.degrees(fa), 40.0, 1e-3), "ForeArmRoll = +1/2 Hand twist")
    check(approx(math.degrees(ar_), -40.0, 1e-3), "ArmRoll = -1/2 Arm twist")
    # roll bones rotate purely about X (y,z stay zero)
    check(approx(got["RightForeArmRoll"][1], 0.0) and approx(got["RightForeArmRoll"][2], 0.0),
          "roll bone is a pure X-axis twist")

    # strength scales the angle linearly: 0.5x -> 20 deg, 0x -> identity.
    half = {p: v[0] for p, v in ar._twist_curves(rot_seq, lambda n: n, tbl, 0.5)}
    check(approx(math.degrees(ar._twist_about_x(half["RightForeArmRoll"])), 20.0, 1e-3),
          "twist_strength 0.5 halves the roll angle")
    zero = {p: v[0] for p, v in ar._twist_curves(rot_seq, lambda n: n, tbl, 0.0)}
    check(approx(zero["RightForeArmRoll"][3], 1.0, 1e-6),
          "twist_strength 0 leaves roll bones at rest")

    # known export formats are exactly the supported set.
    check(set(ar.EXPORT_FORMATS) == {"anim", "fbx", "glb", "gltf", "bvh", "unity"},
          "export format set")


def test_anim_smooth():
    """The optional low-pass reduces frame-to-frame change but is a no-op
    for short windows, and leaves a steady signal untouched."""
    print("anim smooth:")
    import math
    import sifac_anim_retarget as ar

    # window < 3 is a no-op (identity list returned).
    seq = [(0, 0, 0, 1), (0, 0, 0.3, 0.95)]
    check(ar._smooth_quat_seq(seq, 2) is seq, "window<3 is a no-op")

    # A 1-frame spike is attenuated by the low-pass.
    flat = (0.0, 0.0, 0.0, 1.0)
    a = math.radians(60.0)
    spike = (math.sin(a / 2), 0.0, 0.0, math.cos(a / 2))
    seq = [flat, flat, spike, flat, flat]
    out = ar._smooth_quat_seq(seq, 3)
    before = ar._twist_about_x(seq[2])
    after = ar._twist_about_x(out[2])
    check(abs(after) < abs(before), "isolated spike is attenuated")
    # outputs stay unit quaternions
    nrm = math.sqrt(sum(c * c for c in out[2]))
    check(approx(nrm, 1.0, 1e-6), "smoothed quaternion stays normalised")


def test_anim_bundle_parse():
    """The bundle tool reads back a written .anim (paths, keys, hashes)."""
    print("anim bundle parse:")
    import sifac_anim_retarget as ar
    import sifac_anim_to_bundle as ab

    with tempfile.TemporaryDirectory() as td:
        out = Path(td) / "c.anim"
        t = [0.0, 1 / 60, 2 / 60]
        rot = [("Reference/Move/Hips_Position/Hips", [(0, 0, 0, 1)] * 3),
               ("Reference/Move/Hips_Position/Hips/Spine",
                [(0, 0, 0, 1), (0, 0, 0.02, 0.9998), (0, 0, 0.04, 0.9992)])]
        pos = [("Reference/Move/Hips_Position", [(0, 1, 0)] * 3)]
        ar.write_anim(out, "myclip", t, rot, pos, fps=60)

        c = ab.parse_anim(out)
        check(c["name"] == "myclip", "clip name parsed")
        check(c["sample_rate"] == 60, "sample rate parsed")
        check(len(c["rot"]) == 2 and len(c["pos"]) == 1, "curve counts parsed")
        spine = "Reference/Move/Hips_Position/Hips/Spine"
        check(spine in c["rot"] and len(c["rot"][spine]) == 3,
              "rotation curve keys parsed")
        check(abs(c["rot"][spine][2][1][2] - 0.04) < 1e-6,
              "rotation key value parsed (z of last Spine key)")
        check(c["pos"]["Reference/Move/Hips_Position"][0][1] == (0, 1, 0),
              "position key value parsed")
        # the binary binding hash is the CRC32 of the path string
        import zlib
        check(ab.crc32_path(spine) == (zlib.crc32(spine.encode()) & 0xffffffff),
              "crc32 path hash matches Unity binding")


def test_anim_dense_clip():
    """The bundle injector resamples and bakes a DenseClip whose curve layout
    matches the GenericBinding order (no UnityPy needed for the math)."""
    print("anim dense clip:")
    import sifac_anim_to_bundle as ab

    # linear resample onto a 0,0.5,1 grid
    keys = [(0.0, (0.0,)), (1.0, (10.0,))]
    r = ab._resample(keys, [0.0, 0.5, 1.0])
    check(approx(r[0][0], 0.0) and approx(r[1][0], 5.0) and approx(r[2][0], 10.0),
          "linear resample interpolates")
    # hold past the end
    r2 = ab._resample(keys, [2.0])
    check(approx(r2[0][0], 10.0), "resample holds past the last key")

    # build a DenseClip into a minimal template tree
    tree = {
        "m_Name": "template_clip", "m_Legacy": True, "m_Compressed": True,
        "m_SampleRate": 30.0, "m_UseHighQualityCurve": True,
        "m_ClipBindingConstant": {"genericBindings": [], "pptrCurveMapping": []},
        "m_MuscleClip": {
            "m_IndexArray": [-1, -1],
            "m_ValueArrayReferencePose": [],
            "m_ValueArrayDelta": [],
            "m_StartTime": 0.0, "m_StopTime": 9.0,
            "m_Clip": {"data": {
                "m_StreamedClip": {"data": [1, 2, 3], "curveCount": 7},
                "m_DenseClip": {"m_FrameCount": 0, "m_CurveCount": 0,
                                "m_SampleRate": 30.0, "m_BeginTime": 0.0,
                                "m_SampleArray": []},
                "m_ConstantClip": {"data": [1.0]},
            }},
        },
        "m_MuscleClipSize": 999,
    }
    anim = {
        "name": "mine", "sample_rate": 60.0, "stop": 1.0,
        "pos": {"root/Hips_Position": [(0.0, (3.0, 1.0, 0.0)), (0.5, (2.0, 6.0, 0.0)),
                                       (1.0, (0.0, 2.0, 0.0))]},
        "rot": {"root/Hips": [(0.0, (0, 0, 0, 1)), (0.5, (0, 0, 1, 0)), (1.0, (0, 0, 3, 4))]},
    }
    out, frames, ccount, nbind = ab.build_dense_clip(tree, anim, sample_rate=2.0)
    check(frames == 3, "frame count = stop*rate + 1")          # 1.0*2 + 1
    check(ccount == 7, "curve count = 3 (pos) + 4 (rot)")       # 3 + 4
    check(nbind == 2, "two bindings (one pos, one rot)")
    dc = out["m_MuscleClip"]["m_Clip"]["data"]["m_DenseClip"]
    check(len(dc["m_SampleArray"]) == frames * ccount, "sample array is frame*curve")
    # frame 0: position (3,1,0) then quaternion (0,0,0,1)
    check(dc["m_SampleArray"][:7] == [3.0, 1.0, 0.0, 0.0, 0.0, 0.0, 1.0],
          "frame-major layout, position before rotation")
    # streamed/constant emptied; binding order = pos then rot
    sc = out["m_MuscleClip"]["m_Clip"]["data"]["m_StreamedClip"]
    cc = out["m_MuscleClip"]["m_Clip"]["data"]["m_ConstantClip"]
    check(sc["curveCount"] == 0 and sc["data"] == [] and cc["data"] == [],
          "streamed and constant clips emptied (all dense)")
    gb = out["m_ClipBindingConstant"]["genericBindings"]
    check(gb[0]["attribute"] == 1 and gb[1]["attribute"] == 2,
          "binding attributes: 1=position, 2=rotation")
    check(gb[0]["typeID"] == 4 and gb[1]["path"] == ab.crc32_path("root/Hips"),
          "binding typeID=4 (Transform) and CRC32 path hash")
    check(len(out["m_MuscleClip"]["m_ValueArrayDelta"]) == ccount,
          "value-array-delta has one entry per float curve")
    deltas = out["m_MuscleClip"]["m_ValueArrayDelta"]
    first_sample = (3., 1., 0., 0., 0., 0., 1.)
    last_sample = (0., 2., 0., 0., 0., .6, .8)
    check(deltas == [{"m_Start": first, "m_Stop": last} for first, last in zip(first_sample, last_sample)],
          "value-array-delta stores the first and last dense samples of descending and oscillating curves")
    check(out["m_Name"] == "template_clip",
          "clip name kept from template by default")
    check(out["m_MuscleClip"]["m_ValueArrayReferencePose"] == [],
          "reference pose reset to empty (no length mismatch)")

    # Retargeting can pass the sampled channels directly to the same writer.
    # Use a decimated grid so the comparison also checks the in-between frames.
    from copy import deepcopy
    import sifac_anim_retarget as ar
    times = [0, 2 / 59.94, 4 / 59.94]
    rotations = [("root/Hips", [(0, 0, 0, 1), (0, .48, 0, .8772684879), (0, .6, 0, .8)])]
    positions = [("root/Hips_Position", [(0, 1, 0), (.12, .94, .35), (.21, .98, .7)])]
    with tempfile.TemporaryDirectory() as td:
        p = Path(td) / "comparison.anim"
        ar.write_anim(p, "direct", times, rotations, positions, fps=60)
        yaml_tree, *yaml_counts = ab.build_dense_clip(deepcopy(out), ab.parse_anim(p))
    sampled = ab.sampled_clip("direct", times, rotations, positions)
    direct_tree, *direct_counts = ab.build_dense_clip(deepcopy(out), sampled)
    yaml_dense = yaml_tree["m_MuscleClip"]["m_Clip"]["data"]["m_DenseClip"]
    direct_dense = direct_tree["m_MuscleClip"]["m_Clip"]["data"]["m_DenseClip"]
    check(yaml_counts == direct_counts == [5, 7, 2] and
          yaml_tree["m_ClipBindingConstant"] == direct_tree["m_ClipBindingConstant"],
          "direct and YAML outputs use the same DenseClip frame and binding layout")
    check(len(yaml_dense["m_SampleArray"]) == len(direct_dense["m_SampleArray"]) == 35 and
          all(approx(a, b, 1e-8) for a, b in zip(yaml_dense["m_SampleArray"], direct_dense["m_SampleArray"])),
          "direct and YAML outputs agree on native position and rotation lanes")

    # positive-exponent floats must parse (regex includes '+'), and a keyless
    # curve must be dropped without crashing.
    import tempfile as _tf
    with _tf.TemporaryDirectory() as td:
        p = Path(td) / "c.anim"
        p.write_text(
            "%YAML 1.1\n"
            "AnimationClip:\n"
            "  m_Name: c\n"
            "  m_SampleRate: 60\n"
            "  m_PositionCurves:\n"
            "  - curve:\n"
            "      m_Curve:\n"
            "      - serializedVersion: 3\n"
            "        time: 0\n"
            "        value: {x: 1.5e+10, y: 0, z: 0}\n"
            "    path: root/Hips_Position\n"
            "  m_ScaleCurves: []\n")
        c2 = ab.parse_anim(p)
        check("root/Hips_Position" in c2["pos"] and
              c2["pos"]["root/Hips_Position"][0][1][0] == 1.5e10,
              "positive-exponent float (e+NN) parses")

    # a column with no keys is dropped, keeping counts consistent (no IndexError)
    tree2 = {
        "m_Name": "t", "m_SampleRate": 30.0, "m_UseHighQualityCurve": True,
        "m_Legacy": False, "m_Compressed": False,
        "m_ClipBindingConstant": {"genericBindings": [], "pptrCurveMapping": []},
        "m_MuscleClip": {"m_IndexArray": [-1], "m_ValueArrayReferencePose": [0.0],
                         "m_ValueArrayDelta": [], "m_StartTime": 0.0, "m_StopTime": 1.0,
                         "m_Clip": {"data": {
                             "m_StreamedClip": {"data": [], "curveCount": 0},
                             "m_DenseClip": {"m_FrameCount": 0, "m_CurveCount": 0,
                                             "m_SampleRate": 30.0, "m_BeginTime": 0.0,
                                             "m_SampleArray": []},
                             "m_ConstantClip": {"data": []}}}},
        "m_MuscleClipSize": 0,
    }
    anim2 = {"name": "m", "sample_rate": 60.0, "stop": 1.0,
             "pos": {"root/Empty": []},  # keyless -> must be dropped, not crash
             "rot": {"root/Hips": [(0.0, (0, 0, 0, 1)), (1.0, (0, 0, 0, 1))]}}
    o2, fr2, cc2, nb2 = ab.build_dense_clip(tree2, anim2, sample_rate=2.0)
    check(nb2 == 1 and cc2 == 4, "keyless curve dropped; only the rotation remains")
    check(len(o2["m_MuscleClip"]["m_ValueArrayDelta"]) == cc2,
          "value-delta stays in sync after dropping the keyless curve")


def test_bundle_install():
    """Integrity values + SQLite Octo-db scan/patch for installing a mod."""
    print("bundle install:")
    import sqlite3
    import hashlib
    import zlib
    import sifac_bundle_install as bi

    with tempfile.TemporaryDirectory() as td:
        f = Path(td) / "pack_0"
        f.write_bytes(b"hello bundle bytes")
        info = bi.file_info(f)
        check(info["size"] == 18, "size in bytes")
        check(info["md5"] == hashlib.md5(b"hello bundle bytes").hexdigest(),
              "md5 matches")
        check(info["crc32"] == (zlib.crc32(b"hello bundle bytes") & 0xffffffff),
              "crc32 matches")

        # a tiny SQLite "Octo" db: locate then patch the pack row
        db = Path(td) / "octo.db"
        con = sqlite3.connect(db)
        con.execute("CREATE TABLE assetbundle(name TEXT, size INTEGER, md5 TEXT, crc INTEGER)")
        con.execute("INSERT INTO assetbundle VALUES('pack_0', 1, 'old', 0)")
        con.commit(); con.close()

        bi.cmd_patch_db(str(db), str(f), "assetbundle", "name", "pack_0",
                        size_col="size", md5_col="md5", crc_col="crc", dry_run=False)
        con = sqlite3.connect(db)
        row = con.execute("SELECT size, md5, crc FROM assetbundle WHERE name='pack_0'").fetchone()
        con.close()
        check(row[0] == 18 and row[1] == info["md5"] and row[2] == info["crc32"],
              "patch wrote new size/md5/crc into the pack row")


def test_anim_merge():
    """Merging a faithful + a natural clip swaps only the arm group."""
    print("anim merge:")
    import re
    import zlib
    import sifac_anim_merge as am

    def clip(arm_w, leg_w):
        return (
            "%%YAML 1.1\n"
            "AnimationClip:\n"
            "  m_Name: c\n"
            "  m_RotationCurves:\n"
            "  - curve:\n"
            "      m_Curve:\n"
            "      - time: 0\n"
            "        value: {x: 0, y: 0, z: 0, w: %s}\n"
            "    path: root/Spine2/LeftArm\n"
            "  - curve:\n"
            "      m_Curve:\n"
            "      - time: 0\n"
            "        value: {x: 0, y: 0, z: 0, w: %s}\n"
            "    path: root/Hips/LeftLeg\n"
            "  m_PositionCurves:\n"
            "  - curve:\n"
            "      m_Curve:\n"
            "      - time: 0\n"
            "        value: {x: 0, y: 1, z: 0}\n"
            "    path: root/Hips_Position\n"
            "  m_ScaleCurves: []\n" % (arm_w, leg_w))

    with tempfile.TemporaryDirectory() as td:
        f = Path(td) / "faithful.anim"
        n = Path(td) / "natural.anim"
        o = Path(td) / "out.anim"
        f.write_text(clip("0.11", "0.51"))   # faithful: arm w=0.11, leg w=0.51
        n.write_text(clip("0.99", "0.59"))   # natural:  arm w=0.99, leg w=0.59
        am.merge(str(f), str(n), str(o), am.DEFAULT_NATURAL, clip_name="m")
        text = o.read_text()
        # LeftArm must come from NATURAL (w=0.99), LeftLeg from FAITHFUL (w=0.51)
        arm = re.search(r'LeftArm', text)
        # find the value line just before the LeftArm path
        block_arm = text[:text.index("path: root/Spine2/LeftArm")]
        block_leg = text[:text.index("path: root/Hips/LeftLeg")]
        check("w: 0.99" in block_arm.rsplit("- curve:", 1)[-1],
              "LeftArm taken from NATURAL clip")
        check("w: 0.51" in block_leg.rsplit("- curve:", 1)[-1],
              "LeftLeg kept from FAITHFUL clip")
        check("m_PositionCurves:" in text and "Hips_Position" in text,
              "position/root motion kept from faithful")
        # bindings: a rotation binding (attr 2) for the arm path hash
        h = zlib.crc32(b"root/Spine2/LeftArm") & 0xffffffff
        check(("path: %d" % h) in text, "merged clip has arm binding")


def test_anim_target_model():
    """--target-model bakes by absolute world orientation, so the motion is
    faithful on a rig with DIFFERENT bone roll (a plain local-rotation copy is
    not).  Skipped where Blender's bpy module is unavailable."""
    print("anim target-model bake:")
    try:
        import bpy  # noqa: F401
        import math
        import random
        from mathutils import Quaternion, Vector
        import sifac_anim_retarget as ar
    except Exception as e:
        print("  skip (bpy unavailable): %s" % e)
        return

    def wrot(o, nm):
        return (o.matrix_world @ o.pose.bones[nm].matrix).to_3x3().to_quaternion()

    def ang(a, b):
        return math.degrees(2 * math.acos(min(1.0, abs(a.dot(b)))))

    tbl, _rel, _core, _m = ar.load_skeleton()
    bones = [b for b in ["Spine", "Chest", "LeftArm", "LeftForeArm",
                         "RightUpLeg", "Head"] if b in tbl]
    nf = 6
    times = [i / 30.0 for i in range(nf)]
    lbn = {}
    for bi, b in enumerate(bones):
        seq = []
        for i in range(nf):
            q = Quaternion(Vector((0.3, 0.6, 0.2)).normalized(),
                           math.radians(10 + 5 * i + 9 * bi))
            seq.append((q.x, q.y, q.z, q.w))
        lbn[b] = seq

    # reference world rotations on our rebuilt rig
    bpy.ops.wm.read_factory_settings(use_empty=True)
    ob, order = ar.build_sifas_armature(tbl)
    ar._bake_prefab_action(ob, order, tbl, lbn, None, times, 30.0, verbose=False)
    ref = {}
    for b in bones:
        seq = []
        for i in range(nf):
            bpy.context.scene.frame_set(int(round(times[i] * 30.0)))
            bpy.context.view_layer.update()
            seq.append(wrot(ob, b))
        ref[b] = seq

    # a "user model": same joints, perturbed roll + a global yaw, written to FBX
    with tempfile.TemporaryDirectory() as td:
        bpy.ops.wm.read_factory_settings(use_empty=True)
        mdl, _o2 = ar.build_sifas_armature(tbl)
        bpy.context.view_layer.objects.active = mdl
        bpy.ops.object.mode_set(mode='EDIT')
        random.seed(13)
        for eb in mdl.data.edit_bones:
            eb.roll += math.radians(random.uniform(-70, 70))
        bpy.ops.object.mode_set(mode='OBJECT')
        mdl.rotation_euler = (0, 0, math.radians(25))
        for o in bpy.data.objects:
            o.select_set(o is mdl)
        mp = str(Path(td) / "model.fbx")
        bpy.ops.export_scene.fbx(filepath=mp, use_selection=True,
                                 object_types={'ARMATURE'}, add_leaf_bones=False,
                                 axis_forward='-Z', axis_up='Y')

        # bake the motion onto that model
        bpy.ops.wm.read_factory_settings(use_empty=True)
        ob_ref, order3 = ar.build_sifas_armature(tbl)
        mob = ar._bake_onto_model(mp, order3, tbl, lbn, None, times, 30.0,
                                  ob_ref, verbose=False)

        # relative motion (delta from frame 0) is global-frame independent
        worst = 0.0
        for b in bones:
            mseq = []
            for i in range(nf):
                bpy.context.scene.frame_set(int(round(times[i] * 30.0)))
                bpy.context.view_layer.update()
                mseq.append(wrot(mob, b))
            for i in range(nf):
                dref = ref[b][0].inverted() @ ref[b][i]
                dmod = mseq[0].inverted() @ mseq[i]
                worst = max(worst, ang(dref, dmod))
        print("  worst cross-rig motion error: %.4f deg" % worst)
        check(worst < 0.5, "target-model bake faithful across bone-roll difference")


def test_anim_trim_frames():
    """Trim on the source frame grid before sampling."""
    print("anim trim frames:")
    import sifac_anim_retarget as ar

    expected = {"front": (39, 69), "both": (23, 53), "back": (8, 38)}
    for mode, window in expected.items():
        check(ar._trim_frame_range(8, 69, 30, 1.0, mode) == window,
              f"{mode} keeps expected endpoints with an odd overflow")
        check(ar._trim_frame_range(8, 69, 30, 3.0, mode) == (8, 69),
              f"{mode} leaves a shorter clip alone")
    check(ar._trim_frame_range(8, 69, 30000 / 1001, 0.5, "back") == (8, 23),
          "trim rounds seconds on the fractional source frame grid")
    check(ar._trim_frame_range(8, 69, 30, 0, "both") == (8, 69),
          "zero song length disables trim")
    for args in ((69, 8, 30, 1, "front"), (8, 69, 0, 1, "front"),
                 (8, 69, 30, float("nan"), "front"), (8, 69, 30, 1, "unknown")):
        try:
            ar._trim_frame_range(*args)
        except ValueError:
            check(True, f"rejects invalid trim inputs {args}")
        else:
            check(False, f"accepted invalid trim inputs {args}")


def test_anim_song_trim():
    """Compare sampled trim poses and root motion against a full FBX retarget."""
    print("anim song-length trim:")
    try:
        import bpy  # noqa: F401
        import math
        from mathutils import Quaternion, Vector
        import sifac_anim_retarget as ar
        from sifac_anim_to_bundle import parse_anim
    except Exception as e:
        print("  skip (bpy unavailable): %s" % e)
        return

    tbl, rel, _core, _m = ar.load_skeleton()
    with tempfile.TemporaryDirectory() as td:
        # Source frame span 61 gives an odd trim overflow for one second at 30 fps.
        bpy.ops.wm.read_factory_settings(use_empty=True)
        src, _order = ar.build_sifas_armature(tbl)
        sc = bpy.context.scene
        sc.render.fps = 30
        sc.render.fps_base = 1.0
        drive = [b for b in ["Spine", "LeftArm", "RightUpLeg", "Head"] if b in tbl]
        for pb in src.pose.bones:
            pb.rotation_mode = 'QUATERNION'
        for f in (0, 30, 61):
            sc.frame_set(f)
            for bi, b in enumerate(drive):
                q = Quaternion(Vector((0.3, 0.6, 0.2)).normalized(),
                               math.radians(5 + 0.4 * f + 9 * bi))
                src.pose.bones[b].rotation_quaternion = q
                src.pose.bones[b].keyframe_insert("rotation_quaternion", frame=f)
            hips = src.pose.bones["Hips"]
            hips.location = (f / 75, f * f / 7200, 0)
            hips.keyframe_insert("location", frame=f)
        for o in bpy.data.objects:
            o.select_set(o is src)
        bpy.context.view_layer.objects.active = src
        source_rest = str(Path(td) / "rest.fbx")
        bpy.ops.export_scene.fbx(filepath=source_rest, use_selection=True,
                                 object_types={'ARMATURE'}, add_leaf_bones=False,
                                 bake_anim=False)
        sfbx = str(Path(td) / "src.fbx")
        bpy.ops.export_scene.fbx(filepath=sfbx, use_selection=True,
                                 object_types={'ARMATURE'}, add_leaf_bones=False,
                                 bake_anim=True)

        def retarget(name, **kw):
            out = Path(td) / (name + ".anim")
            ar.retarget_file(sfbx, out, "", clip_name="x", verbose=False,
                             source_rest=source_rest, **kw)
            return parse_anim(out)

        missing_bind = Path(td) / "missing-bind.anim"
        try:
            ar.retarget_file(sfbx, missing_bind, "", verbose=False)
        except ValueError as error:
            rejected = "animation-only FBX has no skin bind" in str(error)
        else:
            rejected = False
        check(rejected and not missing_bind.exists(), "animation-only FBX requires a separate bind rig")

        full = retarget("full")
        check(approx(full["stop"], 61 / 30, 1e-7) and full["sample_rate"] == 60,
              "untrimmed source duration and Unity sample-rate metadata")
        check(retarget("keepall", song_length=99.0) == full,
              "a longer song leaves all curves intact")
        check(retarget("default", song_length=1.0) ==
              retarget("front", song_length=1.0, trim_mode="front"),
              "default mode is front")

        spine, hips = rel["Spine"], rel["Hips_Position"]
        full_rot, full_root = full["rot"][spine], full["pos"][hips]
        for mode, first in (("front", 31), ("both", 15), ("back", 0)):
            clip = retarget(mode, song_length=1.0, trim_mode=mode, step=7)
            keys = clip["rot"][spine]
            offsets = [0, 7, 14, 21, 28, 30]
            check(clip["stop"] == 1 and len(keys) == len(offsets) and
                  all(approx(t, offset / 30, 1e-8) for (t, _), offset in zip(keys, offsets)),
                  f"{mode} starts at zero and retains the off-step last frame")
            check(all(approx(abs(sum(a * b for a, b in zip(q, full_rot[first + offset][1]))),
                             1, 1e-6) for (_, q), offset in zip(keys, offsets)),
                  f"{mode} rotations match the selected source frames")
            origin = full_root[0][1]
            baseline = full_root[first][1]
            check(all(approx(v, start - base + orig, 1e-6)
                      for (_, row), offset in zip(clip["pos"][hips], offsets)
                      for v, start, base, orig in zip(row, full_root[first + offset][1], baseline, origin)),
                  f"{mode} root motion rebases from the first retained source frame")
        check(not retarget("no-root", song_length=1.0, trim_mode="both", root_motion=False)["pos"],
              "trim preserves the no-root-motion option")

        sparse = retarget("sparse", step=7)
        check(approx(sparse["stop"], full["stop"], 1e-6),
              "frame decimation retains the authored end frame")

        exact = retarget("exact", frame_start=20, audio_samples=24_001, audio_rate=48_000)
        manual = retarget("manual", frame_start=20, frame_end=36)
        check(exact == manual and approx(exact["stop"], 16 / 30, 1e-7),
              "soundtrack sample count keeps authored motion timing across the fractional end")


def main():
    test_math()
    test_png()
    test_bcn()
    test_fbx_encoder()
    test_builder()
    test_fbx_authored_bone_alias()
    test_fbx_matrix_layout()
    test_up_axis()
    test_texture_pipeline()
    test_camera()
    test_bscam_parse_truncated()
    test_planner()
    test_anim_retarget()
    test_anim_twist_bones()
    test_anim_smooth()
    test_anim_bundle_parse()
    test_anim_dense_clip()
    test_bundle_install()
    test_anim_merge()
    test_anim_target_model()
    test_anim_trim_frames()
    test_anim_song_trim()
    print()
    if _FAILS:
        print(f"{len(_FAILS)} FAILURE(S):")
        for f in _FAILS:
            print("  -", f)
        return 1
    print("ALL TESTS PASSED")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
