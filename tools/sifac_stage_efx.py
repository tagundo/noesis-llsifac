"""Read the width of a PS4 EFX mode-6 ribbon with static inherited scale."""

from math import isfinite
from struct import Struct, unpack_from


_EMITTER_BYTES = 0x1880
_U32 = Struct("<I")
_F32 = Struct("<f")
_NON_SIZE_CURVES = frozenset((0x108, 0x109, 0x10A, 0x10B, 0x118, 0x11F,
                              0x300, 0x302, 0x303, 0x304))


def _static_size_x(record: bytes) -> tuple[float, float, float]:
    if len(record) < _EMITTER_BYTES or unpack_from("<2I", record) != (1, 0x01000000):
        raise ValueError("Expected one complete PS4 EFX emitter record.")
    if any(_U32.unpack_from(record, offset)[0] for offset in (0x310, 0x318, 0x1518, 0x1520,
                                                             0x1560, 0x1568)):
        raise ValueError("Randomized or clamped EFX width requires evaluated particle sizes.")

    offset = _EMITTER_BYTES
    while offset < len(record):
        if offset + 0x40 > len(record):
            raise ValueError("Truncated PS4 EFX curve header.")
        marker, version, _, channel = unpack_from("<4I", record, offset)
        count, = _U32.unpack_from(record, offset + 0x30)
        end = offset + 0x40 + count * 0x10
        if (marker != 0xBEEF3333 or version != 1 or count == 0 or end > len(record)
                or any(_U32.unpack_from(record, key)[0] != 0xBEEF4444
                       for key in range(offset + 0x40, end, 0x10))):
            raise ValueError("Invalid PS4 EFX curve.")
        if channel not in _NON_SIZE_CURVES:
            raise ValueError(f"EFX curve {channel:#x} requires evaluated particle sizes.")
        offset = end

    values = tuple(_F32.unpack_from(record, offset)[0] for offset in (0x30C, 0x1514, 0x155C))
    if any(not isfinite(value) or value < 0 for value in values):
        raise ValueError("PS4 EFX width needs finite nonnegative scales.")
    return values


def read_static_mode6_half_width(carrier: bytes, ribbon: bytes, *, attachment_scale_x: float) -> float:
    """Return the world-space half-width of a child ribbon from two emitter records.

    Pass each record with its own trailing curve data and the X scale entering the
    carrier's attachment. This reads the direct parent-scale inheritance used by
    the PS4 Sakura cannon. Other inheritance modes and dynamic size curves require
    their evaluated particle sizes.
    """
    if not isfinite(attachment_scale_x) or attachment_scale_x < 0:
        raise ValueError("PS4 EFX width needs a finite nonnegative attachment scale.")
    parent_local, parent_width, parent_uniform = _static_size_x(carrier)
    child_local, child_width, child_uniform = _static_size_x(ribbon)
    if _U32.unpack_from(carrier, 0x464)[0] != 0 or _U32.unpack_from(ribbon, 0x464)[0] != 6:
        raise ValueError("Expected a PS4 EFX carrier and its mode-6 ribbon emitter.")
    for record in (carrier, ribbon):
        if any(_U32.unpack_from(record, offset)[0] != expected
               for offset, expected in ((0x380, 1), (0x460, 0), (0x15D4, 1))):
            raise ValueError("Unsupported PS4 EFX ribbon-scale inheritance.")

    parent_size = attachment_scale_x * parent_local * parent_width * parent_uniform
    return parent_size * child_local * child_width * child_uniform
