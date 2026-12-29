"""Bounded, in-memory checks for annotations on a consented primary display."""
from __future__ import annotations

from hashlib import sha256
from io import BytesIO
import math
import time

from PIL import Image

MAX_PIXELS = 8 * 1024 * 1024
MAX_FRAME_AGE_MS = 5000
MAX_TURN_AGE_MS = 90000


def map_region(rect: tuple, bounds: tuple, scale: float) -> tuple | None:
    """Map physical (x, y, width, height) to display-local logical units.

    Bounds use the same origin-and-size convention. Capture metadata elsewhere
    uses edge coordinates, so callers must convert those bounds first.
    """
    if (not isinstance(rect, (tuple, list)) or len(rect) != 4
            or not isinstance(bounds, (tuple, list)) or len(bounds) != 4
            or type(scale) not in (int, float)):
        return None
    values = (*rect, *bounds, scale)
    if any(type(v) not in (int, float) or abs(v) > 2**31 or not math.isfinite(v) for v in values):
        return None
    x, y, width, height = rect
    left, top, display_width, display_height = bounds
    if not (scale > 0 and display_width > 0 and display_height > 0 and width > 0 and height > 0
            and left <= x and top <= y and x + width <= left + display_width
            and y + height <= top + display_height):
        return None
    result = ((x - left) / scale, (y - top) / scale, width / scale, height / scale)
    return result if all(math.isfinite(v) for v in result) else None


def frame_info(image: bytes, metadata: dict, window, display, *, max_age_ms=MAX_FRAME_AGE_MS):
    """Reject incomplete, stale, oversized or unsupported capture metadata."""
    if (not isinstance(window, tuple) or len(window) != 2
            or any(type(value) is not int or value <= 0 for value in window)
            or not display or not display[0] or not metadata.get("target")):
        return None
    try:
        device, bounds = display
        if len(bounds) != 4 or bounds[2] <= bounds[0] or bounds[3] <= bounds[1]:
            return None
        # Native capture reports edges. Normalize to the origin-and-size form
        # used by the mapping contract before computing the frame geometry.
        left, top, right, bottom = bounds
        extent = (left, top, right - left, bottom - top)
        mapped_display = map_region(extent, extent, 1.0)
        if mapped_display is None:
            return None
        captured = int(metadata.get("captured_at_ms", ""))
        age = int(time.time() * 1000) - captured
        if not 0 <= age <= max_age_ms:
            return None
        with Image.open(BytesIO(image)) as frame:
            w, h = frame.size
            if frame.format != "PNG" or w <= 0 or h <= 0 or w * h > MAX_PIXELS:
                return None
            # Capture is the primary display, possibly uniformly downscaled.
            dw, dh = mapped_display[2:]
            if abs(w * dh - h * dw) > max(dw, dh):
                return None
        return {"window": list(window), "display": device, "bounds": list(bounds),
                "target": str(metadata["target"]), "width": w, "height": h,
                "captured_at_ms": captured}
    except (TypeError, ValueError, OSError, OverflowError, Image.DecompressionBombError):
        return None


def same_target(first, second):
    return bool(first and second and all(first.get(key) == second.get(key) for key in
                ("window", "display", "bounds", "target", "width", "height")))


def projection_stamp(display, viewport):
    """Bind a projection to a display identity, its bounds and viewport."""
    if not display or not viewport:
        return None
    return (display[0], tuple(display[1]), viewport)


def fingerprint(image: bytes):
    """Hash decoded pixels so PNG encoding differences do not invalidate a frame."""
    try:
        with Image.open(BytesIO(image)) as frame:
            if frame.width * frame.height > MAX_PIXELS:
                return None
            return sha256(frame.convert("RGB").tobytes()).digest()
    except (OSError, ValueError, Image.DecompressionBombError):
        return None


def unchanged(first: bytes, second: bytes):
    signature = fingerprint(first)
    return signature is not None and signature == fingerprint(second)
