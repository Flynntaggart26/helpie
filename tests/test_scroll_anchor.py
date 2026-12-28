from __future__ import annotations

from io import BytesIO
from pathlib import Path
import sys
import unittest

from PIL import Image, ImageDraw

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "core"))
from scroll_anchor import make_anchor, scroll_shift


class ScrollTests(unittest.TestCase):
    def test_generated_equations_never_follow_underline(self):
        from screen_fixtures import screen_frame
        image, _ = screen_frame()
        line = dict(kind="underline", x1=.1, x2=.5, y1=.3, y2=.3)
        nearby = dict(kind="equation", x=.3, y=.35, text="x = 2")
        distant = dict(kind="equation", x=.9, y=.9, text="x = 2")
        self.assertIsNotNone(make_anchor(image, [line]))
        self.assertIsNone(make_anchor(image, [line, nearby]))
        self.assertIsNone(make_anchor(image, [line, distant]))

    def test_text_moves_disappears_and_has_ambiguous_duplicate(self):
        def frame(rows, x=60, zoom=False):
            image = Image.new("RGB", (400, 400), "white")
            for row in rows:
                ImageDraw.Draw(image).text((x, row), "2x + 3 = 11", fill="black")
            if zoom:
                image = image.resize((600,600)).crop((0,0,400,400))
            out = BytesIO()
            image.save(out, "PNG")
            return out.getvalue()

        line = dict(kind="underline", x1=.15, x2=.45, y1=.30, y2=.30)
        anchor = make_anchor(frame([100]), [line])
        self.assertIsNotNone(anchor)
        self.assertEqual(scroll_shift(anchor, frame([36])), (0, -64/400))
        self.assertEqual(scroll_shift(anchor, frame([36], x=84)), (24/400, -64/400))
        self.assertIsNone(scroll_shift(anchor, frame([100], zoom=True)))
        self.assertIsNone(scroll_shift(anchor, frame([])))
        self.assertIsNone(scroll_shift(anchor, frame([36, 160])))
