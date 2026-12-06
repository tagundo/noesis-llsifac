"""Synthetic binary fixtures for the offline BMARC/BSCM parser."""

from pathlib import Path
from lzma import LZMAError
import struct
import sys
import unittest
import zlib

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import sifac_bmarc as bmarc
from sifac_mathutil import Vec3
from sifac_scene import SubMesh
from test_native import build_arc, make_cmp


def pack_zlib(data):
    compressed = zlib.compress(data)
    return b"cmp\0zlib" + struct.pack("<II", len(compressed), len(data)) + compressed


def archive(*members):
    packed = bytearray(build_arc(members))
    for i, (_kind, _name, payload) in enumerate(members):
        if payload.startswith(b"cmp\0"):
            offset, = struct.unpack_from("<I", packed, 0x30 + 4 * i)
            packed[offset + 6] = 1
    return bytes(packed)


def mesh_member(precision, *, fit_tangents=True, morphs=0):
    """A rigid triangle with a translated draw node."""
    bml = bytearray(b"BML\0" + bytes(24))

    def chunk(tag, body):
        bml.extend(tag + struct.pack("<II", len(body), 0))
        offset = len(bml)
        bml.extend(body)
        bml.extend(bytes(-len(bml) % 4))
        return offset

    node = chunk(b"NODE", struct.pack("<QQ9f", 0, 0, 4, 5, 6, 1, 1, 1, 0, 0, 0))
    mesh = chunk(b"MESH", bytes(98))
    chunk(b"DRAW", struct.pack("<4I", 0, 0, 0, 0))
    bml.extend(bytes(12))
    name = len(bml)
    bml.extend(b"triangle\0")
    struct.pack_into("<QQ", bml, node, name, name + 8)

    records = []
    for index, (x, y) in enumerate(((0, 0), (1, 0), (0, 1))):
        record = struct.pack("<3f4e4B2e2f", x, y, 0, 0, 0, 1, 0, 10, 20, 30, 40, x, y, y, x)
        if fit_tangents:
            directions = (2, 0, 0, 0, (-1 if index == 1 else 1) * 3, 0)
            record += struct.pack("<6f" if precision == 4 else "<3e2x3e2x", *directions)
        records.append(record)
    vertices = b"".join(records)
    vert_offset = len(bml) + 8
    bml.extend(struct.pack("<II", len(vertices), 0) + vertices)
    face_offset = len(bml) + 8
    bml.extend(struct.pack("<II3H", 6, 0, 0, 1, 2))
    face_info = len(bml)
    bml.extend(bytes(20))
    morph_offset = len(bml)
    morph_names = (b"face_base\0", b"face_smile\0")
    for index, text in enumerate(morph_names[:morphs]):
        name_offset = morph_offset + morphs * 16 + sum(map(len, morph_names[:index]))
        bml.extend(struct.pack("<QQ", name_offset, 0))
    for text in morph_names[:morphs]:
        bml.extend(text)
    struct.pack_into("<5Q", bml, mesh, name, vert_offset, face_offset, face_info, morph_offset)
    struct.pack_into("<4BIIIHH4b2B", bml, mesh + 72,
                     0, 0x14, precision, 0, 0, 3, 3, 2, len(records[0]), 0, 0, 0, 0, morphs, 4)
    return bytes(bml)


def morph_texture(offset):
    tex = bytearray(0x20)
    struct.pack_into("<HH", tex, 8, 6, 1)
    tex[0x10] = 0x1B
    struct.pack_into("<I", tex, 0x18, 0x20)
    return bytes(tex) + struct.pack("<4e", offset, 0, 0, 0) * 3 + bytes(24)


def load_mesh(bml, *extra):
    packed = archive(("BML", "model", bml), *extra)
    return bmarc.parse_bmarc(b"BMAR104\0" + packed, "test_model").model.submeshes[0]


class PackedMembersTests(unittest.TestCase):
    def test_wrapped_and_unwrapped_compression(self):
        raw = b"ARC\0native payload" * 127
        lzma = make_cmp(raw)
        for packed in (raw, pack_zlib(raw), lzma, lzma[:4] + b"lzma" + lzma[8:]):
            with self.subTest(tag=packed[:8]):
                self.assertEqual(bmarc._inflate_if_needed(packed), raw)

    def test_wrapper_lengths_and_codec(self):
        raw = b"native payload" * 127
        zlib_data = pack_zlib(raw)
        lzma_data = make_cmp(raw)
        for packed in (zlib_data, lzma_data):
            with self.subTest(tag=packed[:8]):
                with self.assertRaisesRegex(ValueError, "truncated cmp payload"):
                    bmarc._inflate_if_needed(packed[:-1])
                with self.assertRaisesRegex(ValueError, "unknown cmp algorithm"):
                    bmarc._inflate_if_needed(packed[:4] + b"test" + packed[8:])
        for size in (len(raw) - 1, len(raw) + 1):
            with self.assertRaisesRegex(ValueError, "cmp decoded"):
                bmarc._inflate_if_needed(zlib_data[:12] + struct.pack("<I", size) + zlib_data[16:])
        with self.assertRaises((EOFError, LZMAError, ValueError)):
            bmarc._inflate_if_needed(lzma_data[:12] + struct.pack("<I", len(raw) + 1) + lzma_data[16:])
        self.assertEqual(
            bmarc._inflate_if_needed(lzma_data[:12] + struct.pack("<I", len(raw) - 1) + lzma_data[16:]),
            raw[:-1],
        )

    def test_nested_morph_archive_uses_its_own_offset_origin(self):
        nested = archive(("tex", "base", make_cmp(morph_texture(0.5))),
                         ("tex", "smile", pack_zlib(morph_texture(1.25))))
        wrapped = make_cmp(b"BMT\0" + bytes(8) + nested)
        mesh = load_mesh(pack_zlib(mesh_member(4, morphs=2)), ("BMT", "faces", wrapped))
        self.assertEqual(tuple(mesh.positions[0]), (4.5, 5, 6))
        self.assertEqual([target.name for target in mesh.morphs], ["face_smile"])
        self.assertEqual([tuple(value) for value in mesh.morphs[0].position_deltas], [(0.75, 0, 0)] * 3)


class MeshTests(unittest.TestCase):
    def test_tangent_layouts_after_both_uvs(self):
        for precision in (4, 8):
            with self.subTest(format=precision):
                mesh = load_mesh(mesh_member(precision))
                self.assertEqual(mesh.uvs, [(0, 0), (1, 0), (0, 1)])
                self.assertEqual(mesh.uvs2, [(0, 0), (0, 1), (1, 0)])
                self.assertEqual(mesh.triangles, [(0, 2, 1)])
                self.assertEqual(tuple(mesh.positions[1]), (5, 5, 6))
                self.assertEqual([tuple(value) for value in mesh.tangents], [(1, 0, 0)] * 3)
                self.assertEqual([tuple(value) for value in mesh.binormals], [(0, 1, 0), (0, -1, 0), (0, 1, 0)])

    def test_optional_short_tangent_layout_keeps_geometry(self):
        mesh = load_mesh(mesh_member(8, fit_tangents=False))
        self.assertEqual(mesh.triangles, [(0, 2, 1)])
        self.assertEqual((mesh.tangents, mesh.binormals), ([], []))

    def test_legacy_submesh_positional_fields(self):
        uvs = [(0.25, 0.75)]
        mesh = SubMesh("mesh", "mat", [Vec3()], [Vec3(0, 0, 1)], uvs)
        self.assertEqual(mesh.uvs, uvs)


class CameraTests(unittest.TestCase):
    def test_multiple_fov_keys_are_twelve_bytes_each(self):
        header = struct.pack("<4sII4sff4i10fI4Q", b"BSCM", 0, 0, b"v\0\0\0", 30, 20,
                             0, 0, 0, 3, *([0] * 6 + [1, 1, 1, 40]), 0, 0, 0, 0, 116)
        keys = [(0, 40), (7, 15.5), (20, 25)]
        data = header + b"".join(struct.pack("<IIf", index, 0, fov) for index, fov in keys)
        self.assertEqual(bmarc.parse_bscam(data, "camera").camera.fov, keys)


if __name__ == "__main__":
    unittest.main()
