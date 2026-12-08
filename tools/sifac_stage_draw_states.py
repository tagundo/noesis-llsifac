"""Read the authored per-draw names and mesh culling from a SIFAC PS4 BML."""

import argparse
from hashlib import sha256
import json
from pathlib import Path
from struct import Struct, unpack_from


_HEADER = b"BML\x00\x10\x00\x00\x00"
_CHUNK = Struct("<4sII")
_CULL_BYTE = 0x5e


def _name(data, pointer):
    if not pointer:
        return ""
    if pointer >= len(data) or (end := data.find(b"\x00", pointer)) < 0:
        raise ValueError("Invalid BML string pointer.")
    return data[pointer:end].decode("utf-8")


def read_stage_draw_states(data):
    """Return source DRAW rows in serialized order, with resolved chunk references."""
    if len(data) < 28 or not data.startswith(_HEADER):
        raise ValueError("Invalid SIFAC BML header.")
    mesh_count, node_count, material_count, _, draw_count = unpack_from("<5H", data, 12)
    lookup = {tag: [] for tag in (b"NODE", b"MESH", b"MATE", b"DRAW")}
    offset = 28
    while offset + _CHUNK.size <= len(data):
        tag, size, _ = _CHUNK.unpack_from(data, offset)
        start = offset + _CHUNK.size
        end = start + size
        if end > len(data):
            raise ValueError("Invalid SIFAC BML chunk length.")
        if tag in lookup:
            lookup[tag].append((start, size))
        offset = (end + 3) & ~3
    if tuple(map(len, lookup.values())) != (node_count, mesh_count, material_count, draw_count):
        raise ValueError("SIFAC BML chunk counts disagree with the header.")
    nodes, meshes, materials, draws = lookup.values()
    rows = []
    for index, (offset, size) in enumerate(draws):
        if size != 16:
            raise ValueError("Invalid SIFAC BML DRAW length.")
        node, mesh, material, _ = unpack_from("<4I", data, offset)
        if node >= node_count or mesh >= mesh_count or material >= material_count:
            raise ValueError("Invalid SIFAC BML DRAW index.")
        node_offset, node_size = nodes[node]
        mesh_offset, mesh_size = meshes[mesh]
        material_offset, material_size = materials[material]
        if node_size < 16 or mesh_size <= _CULL_BYTE or material_size < 16:
            raise ValueError("Truncated SIFAC BML DRAW reference.")
        node_name, parent_name = unpack_from("<2Q", data, node_offset)
        mesh_name, = unpack_from("<Q", data, mesh_offset)
        mesh_indices, mesh_vertices = unpack_from("<Ii", data, mesh_offset + 0x50)
        material_name, texture_name = unpack_from("<2Q", data, material_offset)
        culling = data[mesh_offset + _CULL_BYTE]
        rows.append({
            "drawIndex": index, "drawPayloadOffset": offset,
            "nodeIndex": node, "nodePayloadOffset": node_offset,
            "nodeName": _name(data, node_name), "parentNodeName": _name(data, parent_name),
            "meshIndex": mesh, "meshPayloadOffset": mesh_offset, "meshName": _name(data, mesh_name),
            "meshIndexCount": mesh_indices, "meshVertexCount": mesh_vertices,
            "materialIndex": material, "materialPayloadOffset": material_offset,
            "materialName": _name(data, material_name), "diffuseTexture": _name(data, texture_name),
            "meshCullingByteOffset": mesh_offset + _CULL_BYTE,
            "meshCullingByte": culling, "baseCulling": "Off" if culling else "Back",
        })
    return rows


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    args = parser.parse_args()
    data = args.source.read_bytes()
    print(json.dumps({"sourceSha256": sha256(data).hexdigest(),
                      "draws": read_stage_draw_states(data)}, indent=2, ensure_ascii=False))
