"""Synthetic, in-memory screen frames for tests. No desktop access."""
from __future__ import annotations

from io import BytesIO
import time

from PIL import Image, ImageDraw

DISPLAY = ("DISPLAY1", (0, 0, 400, 300))


def screen_frame(subject="2x + 1 = 5"):
    image = Image.new("RGB", (400, 300), "white")
    ImageDraw.Draw(image).text((40, 70), subject, fill="black")
    output = BytesIO()
    image.save(output, format="PNG")
    return output.getvalue(), {"captured_at_ms": str(int(time.time() * 1000)), "target": "test",
                               "captured_at": "synthetic", "active_window": "fixture"}
