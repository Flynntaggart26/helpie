from __future__ import annotations

from io import BytesIO
from pathlib import Path
import sys
import unittest

from PIL import Image, ImageDraw

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "core"))
from scroll_anchor import make_anchor, vertical_shift


class ScrollTests(unittest.TestCase):
    def test_text_moves_disappears_and_has_ambiguous_duplicate(self):
        def frame(rows):
            image = Image.new("RGB", (400, 400), "white")
            for row in rows:
                ImageDraw.Draw(image).text((60, row), "2x + 3 = 11", fill="black")
            out = BytesIO()
            image.save(out, "PNG")
            return out.getvalue()

        line = dict(kind="underline", x1=.15, x2=.45, y1=.30, y2=.30)
        anchor = make_anchor(frame([100]), [line])
        self.assertIsNotNone(anchor)
        self.assertEqual(vertical_shift(anchor, frame([36])), -64/400)
        self.assertIsNone(vertical_shift(anchor, frame([])))
        self.assertIsNone(vertical_shift(anchor, frame([36, 160])))
