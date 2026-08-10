"""Addressable deterministic draws for the fictional YieldBridge simulator.

The generator deliberately has no mutable random state.  Adding a new telemetry
channel therefore cannot shift any existing channel's values.
"""

from __future__ import annotations

import hashlib
import math


_UINT64_DENOMINATOR = 1 << 64


def _validate_address(
    seed: int,
    lot_ordinal: int,
    global_device_ordinal: int,
    channel: str,
    draw_index: int,
) -> None:
    if not isinstance(seed, int) or isinstance(seed, bool) or not 0 <= seed <= 4_294_967_295:
        raise ValueError("seed must be an unsigned 32-bit integer")
    if not isinstance(lot_ordinal, int) or isinstance(lot_ordinal, bool) or lot_ordinal < 1:
        raise ValueError("lot_ordinal must be positive")
    if (
        not isinstance(global_device_ordinal, int)
        or isinstance(global_device_ordinal, bool)
        or global_device_ordinal < 1
    ):
        raise ValueError("global_device_ordinal must be positive")
    if not isinstance(channel, str) or not channel:
        raise ValueError("channel must not be empty")
    if not isinstance(draw_index, int) or isinstance(draw_index, bool) or draw_index < 0:
        raise ValueError("draw_index must be non-negative")


def uniform_draw(
    seed: int,
    lot_ordinal: int,
    global_device_ordinal: int,
    channel: str,
    draw_index: int,
) -> float:
    """Return the frozen SHA-256-addressed uniform draw in the open interval (0, 1)."""

    _validate_address(seed, lot_ordinal, global_device_ordinal, channel, draw_index)
    key = (
        f"yb-sim-v1|{seed}|{lot_ordinal}|{global_device_ordinal}|"
        f"{channel}|{draw_index}"
    )
    digest = hashlib.sha256(key.encode("utf-8")).digest()
    return (int.from_bytes(digest[0:8], byteorder="big", signed=False) + 0.5) / _UINT64_DENOMINATOR


def normal_draw(
    seed: int,
    lot_ordinal: int,
    global_device_ordinal: int,
    channel: str,
    draw_index: int = 0,
) -> float:
    """Return an addressed standard-normal draw using the frozen Box-Muller formula.

    Normal address ``n`` consumes uniform draw indices ``2*n`` and ``2*n+1`` at
    the same channel address.  Adjacent normal addresses consequently never
    share a uniform input.
    """

    if not isinstance(draw_index, int) or isinstance(draw_index, bool) or draw_index < 0:
        raise ValueError("draw_index must be non-negative")
    u1 = uniform_draw(
        seed, lot_ordinal, global_device_ordinal, channel, 2 * draw_index
    )
    u2 = uniform_draw(
        seed, lot_ordinal, global_device_ordinal, channel, 2 * draw_index + 1
    )
    return math.sqrt(-2.0 * math.log(u1)) * math.cos(2.0 * math.pi * u2)
