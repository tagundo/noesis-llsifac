"""Decode original PS4 MAD stage render state without decoding textures or mesh data."""

from dataclasses import dataclass
from struct import unpack_from


@dataclass(frozen=True)
class StageMaterialState:
    group: int
    blend_preset: int
    alpha_reference: int
    alpha_comparison: int
    alpha_enable: int
    depth_write: bool
    culling_override: int | None

    @property
    def alpha_to_coverage(self) -> bool:
        return bool(self.alpha_enable)


def read_stage_material_states(data: bytes) -> dict[str, StageMaterialState]:
    """Return PS4 group, blend preset, alpha state and depth for each named material.

    Blend preset 1 disables blending. Preset 0 uses SrcAlpha/OneMinusSrcAlpha
    on RGB and OneMinusDstAlpha/One on alpha, with Add on both channels.
    Other numeric presets are kept so a target can reject an unsupported mode.
    Culling override values are source selectors, with 1 Off, 2 Back, 3 Front.
    An absent override leaves the original mesh's instance-specific culling.
    """
    if len(data) < 0x1C or not data.startswith(b"mad\x00200\x00"):
        raise ValueError("Expected a PS4 MAD version 200 material table.")
    count, = unpack_from("<H", data, 0x0A)
    table, = unpack_from("<I", data, 0x18)
    table_end = table + count * 0x60
    if not count or not 0x1C <= table <= table_end <= len(data):
        raise ValueError("The PS4 MAD material table is truncated.")

    result = {}
    for offset in range(table, table_end, 0x60):
        name_offset, flags, render_mask, render_bits = unpack_from("<IIII", data, offset + 4)
        end = data.find(b"\0", name_offset)
        if not table_end <= name_offset < end:
            raise ValueError("The PS4 MAD material name is invalid.")
        name = data[name_offset:end].decode("utf-8")
        if name in result:
            raise ValueError(f"Duplicate PS4 MAD material name {name}.")
        if flags & 0x0C:
            reference, comparison = data[offset + 0x1E:offset + 0x20]
        else:
            reference, comparison = 0x7F, 6
        override = data[offset + 0x2A] if flags & 0x400 else None
        if override is not None and override not in (1, 2, 3):
            raise ValueError(f"Unsupported PS4 MAD culling override {override} for {name}.")
        result[name] = StageMaterialState(
            group=data[offset + 0x28] if flags & 1 else 0,
            blend_preset=data[offset + 0x1D] if flags & 2 else 1,
            alpha_reference=reference,
            alpha_comparison=comparison,
            alpha_enable=(render_bits >> 1) & 7 if render_mask & 8 else 0,
            depth_write=bool(render_bits & 4) if render_mask & 4 else True,
            culling_override=override,
        )
    return result
