"""Project crop-relative points onto the physical display's normalized plane."""
from __future__ import annotations

import math


def _numbers(values, size):
    if not isinstance(values, (tuple, list)) or len(values) != size:
        return None
    # Windows physical coordinates fit in a signed 32-bit integer. Bound
    # inputs before arithmetic, including arbitrary-precision Python integers.
    if any(type(v) not in (int, float) or abs(v) > 2**31 or not math.isfinite(v) for v in values):
        return None
    return tuple(values)


def valid_box(box):
    """Return a finite, positive-area physical rectangle, or None."""
    values = _numbers(box, 4)
    if not values or not (values[0] < values[2] and values[1] < values[3]):
        return None
    return values


def project(selection: dict, xy: tuple, stamps: tuple) -> tuple | None:
    """Map one normalized crop point once, only for an unchanged target."""
    if (not isinstance(selection, dict) or not isinstance(stamps, (tuple, list))
            or len(stamps) != 2 or stamps[0] is None or stamps[0] != stamps[1]):
        return None
    bounds = valid_box(selection.get("bounds"))
    region = valid_box(selection.get("region"))
    point = _numbers(xy, 2)
    if not bounds or not region or not point:
        return None
    l, t, r, b = bounds
    x1, y1, x2, y2 = region
    x, y = point
    if not (l <= x1 < x2 <= r and t <= y1 < y2 <= b and 0 <= x <= 1 and 0 <= y <= 1):
        return None
    return ((x1 - l + x * (x2 - x1)) / (r - l),
            (y1 - t + y * (y2 - y1)) / (b - t))
