"""Track a distinctive text patch across local frames."""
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


def scroll_shift(anchor, png):
    w, h, left, right, top, pattern = anchor
    with Image.open(BytesIO(png)) as im:
        if im.size != (w, h):
            return None
        pixels = im.convert("L").tobytes()
    stride = right-left
    rows = [pattern[i:i+stride] for i in range(0, len(pattern), stride)]
    probe = max(range(len(rows)), key=lambda i: len(set(rows[i])))
    start = 0
    found = None
    for _ in range(2048):
        offset = pixels.find(rows[probe], start)
        if offset < 0:
            return found
        start = offset + 1
        x, y = offset % w, offset // w - probe
        if x+stride > w or y < 0 or y+len(rows) > h:
            continue
        if all(pixels.startswith(row, (y+i)*w+x) for i, row in enumerate(rows)):
            if found is not None:
                return None
            found = ((x-left)/w, (y-top)/h)
    return None
