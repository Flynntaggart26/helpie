"""Local vertical tracking for underlined text. Never persist the source frame."""
from __future__ import annotations

from io import BytesIO
from PIL import Image


def make_anchor(png, items):
    line = next((i for i in items if i["kind"] == "underline"), None)
    if not line:
        return None
    try:
        with Image.open(BytesIO(png)) as im:
            w, h = im.size
            if w*h > 8*1024*1024:
                return None
            left, right = sorted(round(line[k]*w) for k in ("x1", "x2"))
            right = min(left + 128, right)
            bottom = max(0, round(min(line["y1"], line["y2"])*h) - 4)
            top = max(0, bottom - 20)
            if right-left < 12 or bottom-top < 6:
                return None
            patch = im.crop((left, top, right, bottom)).convert("L")
            lo, hi = patch.getextrema()
            if hi-lo < 32:
                return None
            return (w, h, left, right, top, patch.tobytes())
    except (OSError, ValueError, Image.DecompressionBombError):
        return None


def vertical_shift(anchor, png):
    w, h, left, right, top, pattern = anchor
    with Image.open(BytesIO(png)) as im:
        if im.size != (w, h):
            return None
        strip = im.crop((left, 0, right, h)).convert("L").tobytes()
    stride = right-left
    offset = strip.find(pattern)
    if offset < 0 or offset % stride or strip.find(pattern, offset+1) >= 0:
        return None
    return (offset//stride-top)/h
