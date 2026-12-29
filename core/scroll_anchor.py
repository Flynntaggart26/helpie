"""Track a distinctive text patch across local frames."""
from __future__ import annotations

from io import BytesIO
from PIL import Image


def make_anchor(png, items):
    # A generated answer may depend on givens outside the underlined patch.
    # Only a standalone underline can safely follow its local source text.
    if len(items) != 1 or items[0]["kind"] != "underline":
        return None
    line = next((i for i in items if i["kind"] == "underline"), None)
    if not line:
        return None
    try:
        with Image.open(BytesIO(png)) as im:
            w, h = im.size
            if w*h > 8*1024*1024:
                return None
            left, right = sorted(round(line[k]*w) for k in ("x1", "x2"))
            if right - left > 1024:
                return None
            left, right = max(0, left - 4), min(w, right + 4)
            bottom = max(0, round(min(line["y1"], line["y2"])*h) - 4)
            top = max(0, bottom - 32)
            if right-left < 12 or bottom-top < 6:
                return None
            color_patch = im.crop((left, top, right, bottom)).convert("RGB")
            patch = color_patch.convert("L")
            lo, hi = patch.getextrema()
            if hi-lo < 32:
                return None
            anchor = (w, h, left, right, top, patch.tobytes(), color_patch.tobytes())
            # A patch already repeated in the source cannot identify one target.
            return anchor if scroll_shift(anchor, png) == (0, 0) else None
    except (OSError, ValueError, Image.DecompressionBombError):
        return None


def scroll_shift(anchor, png):
    try:
        return _scroll_shift(anchor, png)
    except (OSError, ValueError, Image.DecompressionBombError):
        return None


def _scroll_shift(anchor, png):
    w, h, left, right, top, pattern, color_pattern = anchor
    with Image.open(BytesIO(png)) as im:
        if im.size != (w, h):
            return None
        pixels = im.convert("L").tobytes()
        rgb = im.convert("RGB")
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
            if rgb.crop((x, y, x+stride, y+len(rows))).tobytes() != color_pattern:
                continue
            if found is not None:
                return None
            found = ((x-left)/w, (y-top)/h)
    return None
