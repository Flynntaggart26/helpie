"""Bounded, in-memory checks for annotations on a consented primary display."""
from __future__ import annotations

from hashlib import sha256
from io import BytesIO
import time

from PIL import Image

MAX_PIXELS = 8 * 1024 * 1024
MAX_FRAME_AGE_MS = 5000
MAX_TURN_AGE_MS = 90000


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
        captured = int(metadata.get("captured_at_ms", ""))
        age = int(time.time() * 1000) - captured
        if not 0 <= age <= max_age_ms:
            return None
        with Image.open(BytesIO(image)) as frame:
            w, h = frame.size
            if frame.format != "PNG" or w <= 0 or h <= 0 or w * h > MAX_PIXELS:
                return None
            # Capture is the primary display, possibly uniformly downscaled.
            dw, dh = bounds[2] - bounds[0], bounds[3] - bounds[1]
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
