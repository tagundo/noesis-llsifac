"""Inspect source stage resource identities without rendering or decoding pixels."""

from collections import defaultdict
from hashlib import sha256
from math import isfinite
from mmap import ACCESS_READ, mmap
import re
from pathlib import Path
from struct import error as StructError, unpack_from
import zlib

from sifac_native import decompress_cmp, parse_arc


_MAX_ASSET_BYTES = 32 << 20
_MAX_ARCHIVE_BYTES = 256 << 20
_MAX_MEMBERS = 1024
_MAX_RESOURCES = 512
_MAX_VISITED = 8192
_CONTROL_NAMES = {"gimmick_data.gmk": "gimmicks", "light_data.lgt": "lighting", "laser_data.lsb": "laser"}
_EFFECT_FILE = re.compile(r"ef_(\d+)(?:_|$)", re.IGNORECASE)
_SHADER_EXTENSIONS = {".shg", ".shp", ".sarc", ".gcn"}


class _InspectionLimit(ValueError):
    pass


def _uint(data, offset):
    return unpack_from("<I", data, offset)[0]


def _name(data, start, stop=None, encoding="utf-8"):
    if not 0 <= start < len(data):
        raise ValueError("Invalid source string offset.")
    end = min(stop or start + 256, len(data))
    value, separator, _ = bytes(data[start:end]).partition(b"\0")
    if not separator or not value:
        raise ValueError("Missing source resource name.")
    return value.decode(encoding)


def identity(name, data, members=()):
    result = {"name": name, "bytes": len(data), "sha256": sha256(data).hexdigest()}
    if members:
        result["memberPath"] = list(members)
    return result


def _texture(data):
    if len(data) < 40 or data[:4] != b"btx\0":
        raise ValueError("Invalid source BTX header.")
    width, height = unpack_from("<HH", data, 8)
    payload, = unpack_from("<I", data, 0x18)
    if not width or not height or not 40 <= payload < len(data):
        raise ValueError("Invalid source BTX dimensions or payload offset.")
    return {"texture": _name(data, _uint(data, 0x24)), "width": width, "height": height,
            "format": data[0x10], "mipCount": data[0x12], "cube": bool(data[0x17])}


def _skip_curve(data, start):
    marker, version = unpack_from("<II", data, start)
    keys = _uint(data, start + 0x30)
    end = start + 0x40 + keys * 0x10
    if marker != 0xBEEF3333 or version != 1 or not 0 < keys <= 256 or end > len(data):
        raise ValueError("Unsupported source EFX curve layout.")
    return end, _uint(data, start + 0x0C)


def _emitter(data, start, depth):
    end = start + 0x1880
    if end > len(data) or depth >= 8 or data[start] != 1:
        raise ValueError("Unsupported source EFX emitter layout.")
    curves, children = unpack_from("<II", data, start + 0xA8)
    if curves > 64 or children > 64:
        raise ValueError("Unsupported source EFX emitter counts.")
    row = {"name": _name(data, start + 0x28, start + 0xA8, "cp932"), "offset": start,
           "blendPreset": _uint(data, start + 0x588),
           "curveChannels": [], "textureSlots": [], "children": []}
    for slot in range(10):
        offset = start + 0x598 + slot * 0x134
        index, flags = unpack_from("<iI", data, offset + 4)
        if index >= 0 and flags & 1:
            columns, rows, mode, rate = unpack_from("<4I", data, offset + 0x14)
            row["textureSlots"].append({"slot": slot, "resourceIndex": index, "flags": flags,
                                        "columns": columns, "rows": rows, "mode": mode, "rate": rate})
    for _ in range(curves):
        end, channel = _skip_curve(data, end)
        row["curveChannels"].append(channel)
    for _ in range(children):
        end, child = _emitter(data, end, depth + 1)
        row["children"].append(child)
    return end, row


def _effect(data):
    if (len(data) < 0x220 or _uint(data, 0) != 0x05080201 or _uint(data, 8) != len(data)
            or _uint(data, 0xB8) or _uint(data, 0xBC) > 64):
        raise ValueError("Unsupported source EFX header.")
    end, emitters = 0x1D0, []
    for _ in range(_uint(data, 0xBC)):
        end, row = _emitter(data, end, 0)
        emitters.append(row)
    count, reserved = unpack_from("<II", data, end)
    end += 0x50
    if reserved or count > _MAX_RESOURCES or end + count * 0x230 != len(data):
        raise ValueError("Unsupported source EFX resource table layout.")
    textures = []
    for index in range(count):
        offset = end + index * 0x230
        if _uint(data, offset) != 0xBEEF5555:
            raise ValueError("Unknown source EFX resource record.")
        textures.append({"index": index, "name": _name(data, offset + 4, offset + 0x104)})
    return {"ticksPerSecond": _uint(data, 0xE4), "emitters": emitters, "textures": textures}


def _material(data):
    if len(data) < 60 or data[:8] != b"mad\x00200\0":
        raise ValueError("Unsupported source MAD material header.")
    materials, = unpack_from("<H", data, 10)
    textures, shaders = unpack_from("<HH", data, 40)
    material_start, texture_start, shader_start = _uint(data, 24), _uint(data, 48), _uint(data, 52)
    tables = ((materials, material_start, 0x60), (textures, texture_start, 0x30), (shaders, shader_start, 0x30))
    for count, offset, stride in tables:
        if count and (offset < 60 or offset + count * stride > len(data)):
            raise ValueError("Invalid source MAD table bounds.")
    programs = []
    for index in range(shaders):
        offset = shader_start + index * 0x30
        name = _name(data, _uint(data, offset + 4))
        first, = unpack_from("<h", data, offset + 18)
        count = data[offset + 22]
        if count and (first < 0 or first + count > textures):
            raise ValueError("Invalid source MAD shader texture range.")
        slots = []
        for texture in range(first, first + count):
            code, file, _, slot = unpack_from("<4I", data, texture_start + texture * 0x30)
            slots.append({"slot": _name(data, slot) if slot else None,
                          "file": _name(data, file) if code and file else None, "fileHashWord": code})
        programs.append({"name": name, "textures": slots})
    bindings = []
    for index in range(materials):
        offset = material_start + index * 0x60
        first, count = unpack_from("<HB", data, offset + 0x24)
        if count and first + count > len(programs):
            raise ValueError("Invalid source MAD shader index range.")
        bindings.append({"material": _name(data, _uint(data, offset + 4)), "shaderIndices": list(range(first, first + count))})
    return {"shaders": programs, "materialBindings": bindings}


def _model_nodes(data):
    """Read authored BML NODE names without loading the mesh or textures."""
    nodes, offset = [], 28
    while offset + 12 <= len(data) and data[offset:offset + 4] != b"\0\0\0\0":
        tag, size = unpack_from("<4sI", data, offset)
        start = offset + 12
        end = start + size
        if end > len(data):
            raise ValueError("Invalid source BML section length.")
        if tag == b"NODE":
            if size < 16 or len(nodes) >= _MAX_MEMBERS:
                raise ValueError("Invalid source BML node table.")
            name, parent = unpack_from("<QQ", data, start)
            if parent >= len(data):
                raise ValueError("Invalid source BML parent name offset.")
            nodes.append({"name": _name(data, name), "parent": _name(data, parent) if parent and data[parent] else None})
        offset = (end + 3) & ~3
    return nodes


def _take(data, name):
    if len(data) < 24:
        raise ValueError("Truncated source animation header.")
    fps, end = unpack_from("<ff", data, 16)
    if not all(map(isfinite, (fps, end))) or fps < 0 or end < 0:
        raise ValueError("Invalid source animation clock.")
    return {"take": Path(name).stem, "fps": fps, "endFrame": end}


def _decode(data):
    tag, packed, size = unpack_from("<4sII", data, 4)
    if not 0 < packed <= len(data) - 16 or not 0 < size <= _MAX_ASSET_BYTES:
        raise ValueError("Source CMP size exceeds the inspection limit.")
    if tag.lower() == b"lzma" and packed >= 5 and _uint(data, 17) <= _MAX_ASSET_BYTES:
        raw = decompress_cmp(bytes(data[:16 + packed]))
    elif tag.lower() == b"zlib":
        raw = zlib.decompressobj().decompress(data[16:16 + packed], size + 1)
    else:
        raise ValueError("Unsupported source CMP codec or dictionary size.")
    if len(raw) != size:
        raise ValueError("Source CMP length differs after decoding.")
    return memoryview(raw)


def _stem(name):
    return Path(name.replace("\\", "/")).stem.casefold()


def asset_binding(candidates):
    # A repeated byte-identical member is a single possible binary, even when it
    # occurs in multiple original resource packs. Distinct hashes are ambiguous.
    matches = list(dict.fromkeys(item["sha256"] for item in candidates))
    status = {0: "missing", 1: "resolved"}.get(len(matches), "ambiguous")
    return {"status": status, "candidates": candidates}


def inspect_inputs(assets, archives, issues):
    """Return resources and decoded-control bytes, following bounded archive members."""
    report = {key: [] for key in ("archives", "files", "models", "takes", "effects", "textures", "materials",
                                  "shaderFiles", "unread")}
    controls = defaultdict(list)
    assets, archives = tuple(map(Path, assets)), tuple(map(Path, archives))
    archive_paths = set(archives)
    visited = 0

    def scan(data, path, names=(), depth=0):
        nonlocal visited
        visited += 1
        if (visited > _MAX_VISITED or sum(len(rows) for rows in report.values())
                + sum(len(rows) for rows in controls.values()) >= _MAX_RESOURCES):
            raise _InspectionLimit("Too many nested source stage resources to inspect.")
        name = names[-1] if names else path.name
        suffix = Path(name).suffix.casefold()
        tag = bytes(data[:4])
        if depth >= 8:
            raise ValueError("Source archive has too many nested levels.")
        if tag == b"cmp\0":
            with _decode(data) as decoded:
                scan(decoded, path, names, depth + 1)
            return
        shader_file = suffix in _SHADER_EXTENSIONS or any(Path(parent).suffix.casefold() == ".sarc"
                                                            for parent in (path.name, *names[:-1]))
        if shader_file:
            report["shaderFiles"].append({**identity(path.name, data, names), "sourceFormat": suffix.lstrip(".")})
        if tag in (b"ARC\0", b"BMAR"):
            offset = 8 if tag == b"BMAR" else 0
            with data[offset:] as container:
                if len(container) < 48 or _uint(container, 8) > _MAX_MEMBERS:
                    raise ValueError("Source archive has too many members or a truncated header.")
                entries = parse_arc(container)
                for member, start, size in entries:
                    if not 0 <= start <= len(container) or not 0 <= size <= len(container) - start:
                        raise ValueError("Invalid source archive member range.")
                    if size:
                        with container[start:start + size] as content:
                            member_path = (*names, member)
                            try:
                                scan(content, path, member_path, depth + 1)
                            except _InspectionLimit:
                                raise
                            except (ValueError, StructError, zlib.error) as error:
                                record = identity(path.name, content, member_path)
                                report["unread"].append(record)
                                issues.append({"role": "asset", **record, "detail": str(error)})
            return
        if shader_file and tag not in (b"btx\0", b"mad\0"):
            return
        child_or_file = identity(path.name, data, names) if (tag in (b"btx\0", b"mad\0", b"BML\0", b"ANHD")
                            or suffix in _SHADER_EXTENSIONS | {".efx", ".efxa", ".btx", ".mad", ".gmk", ".lgt", ".lsb"}
                            or not names) else None
        if child_or_file is None:
            return
        if name.casefold() in _CONTROL_NAMES:
            if len(data) > 1 << 20:
                raise ValueError("Source stage control exceeds the inspection limit.")
            controls[_CONTROL_NAMES[name.casefold()]].append((child_or_file, bytes(data)))
        elif tag == b"btx\0" or suffix == ".btx":
            report["textures"].append({**child_or_file, **_texture(data)})
        elif tag == b"mad\0" or suffix == ".mad":
            report["materials"].append({**child_or_file, **_material(data)})
        elif tag == b"BML\0":
            report["models"].append({**child_or_file, "nodes": _model_nodes(data)})
        elif tag == b"ANHD":
            take_name = next((parent for parent in reversed((path.name, *names))
                              if Path(parent).suffix.casefold() == ".bmarc"), name)
            report["takes"].append({**child_or_file, **_take(data, take_name)})
        elif suffix == ".efx":
            match = _EFFECT_FILE.match(_stem(name))
            row = {**child_or_file, "registryId": int(match[1]) if match else None}
            try:
                report["effects"].append({**row, **_effect(data)})
            except (ValueError, StructError) as error:
                report["effects"].append(row)
                issues.append({"role": "asset", **row, "detail": str(error)})
        else:
            report["unread"].append(child_or_file)
            issues.append({"role": "asset", **child_or_file, "detail": "Unrecognized source asset for stage inspection."})

    for path in dict.fromkeys((*archives, *assets)):
        try:
            with path.open("rb") as stream:
                if not 0 < path.stat().st_size <= _MAX_ARCHIVE_BYTES:
                    raise ValueError("Source stage asset size exceeds the inspection limit.")
                with mmap(stream.fileno(), 0, access=ACCESS_READ) as source, memoryview(source) as data:
                    category = "archives" if path in archive_paths else "files"
                    report[category].append(identity(path.name, data))
                    scan(data, path)
        except _InspectionLimit as error:
            issues.append({"role": "asset", "name": path.name, "detail": str(error)})
            break
        except (OSError, ValueError, StructError, zlib.error) as error:
            issues.append({"role": "asset", "name": path.name, "detail": str(error)})

    textures = defaultdict(list)
    for row in report["textures"]:
        for alias in {_stem(row["texture"]), _stem((row.get("memberPath") or [row["name"]])[-1])}:
            textures[alias].append({key: row[key] for key in ("name", "sha256", "memberPath") if key in row})
    for effect in report["effects"]:
        for resource in effect.get("textures", []):
            resource["asset"] = asset_binding(textures[_stem(resource["name"])])
        emitters = list(effect.get("emitters", []))
        while emitters:
            emitter = emitters.pop()
            emitters.extend(emitter["children"])
            for slot in emitter["textureSlots"]:
                index = slot["resourceIndex"]
                slot["resource"] = effect["textures"][index]["name"] if index < len(effect["textures"]) else None
                if slot["resource"] is None:
                    issues.append({"role": "asset", "name": effect["name"], "detail": "Dangling EFX texture index.",
                                   "emitter": emitter["name"], "resourceIndex": index})
    for material in report["materials"]:
        for shader in material["shaders"]:
            for slot in shader["textures"]:
                if slot["file"]:
                    slot["asset"] = asset_binding(textures[_stem(slot["file"])])
    return report, controls


def link_gimmicks(raw, descriptors, timeline, resources):
    """Link verified ordinary group selectors and effect registry indices."""
    marker, label = b"SYM\0\x18\0\0\0", b"s_gimmick_datas\0"
    choices = []
    offset = raw.find(marker, 12)
    while 0 <= offset <= len(raw) - 36:
        start, name, size = unpack_from("<QQ4xI", raw, offset + 12)
        if offset % 4 == 0 and raw[name:name + len(label)] == label:
            choices.append((start, size))
        offset = raw.find(marker, offset + len(marker))
    if len(choices) != 1 or choices[0][1] != len(descriptors) * 0x70:
        raise ValueError("Source GMK table disagrees with the descriptor decoder.")
    effect_assets = defaultdict(list)
    for row in resources["effects"]:
        effect_assets[row["registryId"]].append({key: row[key] for key in ("name", "sha256", "memberPath") if key in row})
    groups, rows = defaultdict(list), []
    for ordinal, descriptor in enumerate(descriptors):
        row = {**descriptor, "ordinal": ordinal}
        _, group, variant = descriptor["unknownIds"]
        if variant == -1 and 0 <= group <= 6:
            groups[group].append(ordinal)
        if row["kind"] in (4, 6):
            decoded = row.get("particleEffect", {}).get("resourceIndex")
            value = decoded if type(decoded) is int else _uint(raw, choices[0][0] + ordinal * 0x70 + 0x58)
            row.update(effectRegistryId=value, effectAsset=asset_binding(effect_assets[value]))
        rows.append(row)
    cues = [{**cue, "descriptorOrdinals": groups[cue["group"]],
             "descriptorStatus": "resolved" if groups[cue["group"]] else "missing"}
            for cue in (timeline or {}).get("cue_groups", []) if cue["ordinary"]]
    return {"descriptors": rows, "ordinaryCueLinks": cues}
