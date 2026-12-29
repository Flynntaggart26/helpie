from __future__ import annotations

from io import BytesIO
from pathlib import Path
import sys
import tempfile
import time
import unittest
from unittest.mock import Mock, patch

from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "core"))
import screen_grounding
import scroll_anchor
import viewport_guard


class ScreenMappingTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(dir=ROOT)
        self.addCleanup(self.temp.cleanup)
        self.addCleanup(viewport_guard.stop)

    def test_screen_mapping(self):
        self.assertEqual(screen_grounding.map_region(
            (-1800, 120, 120, 60), (-1920, 0, 1920, 1080), 1.5), (80, 80, 80, 40))
        self.assertEqual(screen_grounding.map_region((0, 0, 150, 75), (0, 0, 1920, 1080), 1.5),
                         (0, 0, 100, 50))

    def test_invalid_mapping(self):
        for scale in (0, -1, float("nan"), float("inf")):
            with self.subTest(scale=scale):
                self.assertIsNone(screen_grounding.map_region((0, 0, 10, 10), (0, 0, 100, 100), scale))
        self.assertIsNone(screen_grounding.map_region((-1, 0, 10, 10), (0, 0, 100, 100), 1))
        self.assertIsNone(screen_grounding.map_region((95, 0, 10, 10), (0, 0, 100, 100), 1))

    @staticmethod
    def frame(rows):
        image = Image.new("RGB", (400, 400), "white")
        for row in rows:
            ImageDraw.Draw(image).text((60, row), "2x + 3 = 11", fill="black")
        out = BytesIO()
        image.save(out, "PNG")
        return out.getvalue()

    def test_duplicate_matches_hide_mark(self):
        line = dict(kind="underline", x1=.15, x2=.45, y1=.30, y2=.30)
        anchor = scroll_anchor.make_anchor(self.frame([100]), [line])
        self.assertIsNotNone(anchor)
        self.assertEqual(scroll_anchor.scroll_shift(anchor, self.frame([36])), (0, -64 / 400))
        self.assertIsNone(scroll_anchor.scroll_shift(anchor, self.frame([36, 160])))
        self.assertIsNone(scroll_anchor.make_anchor(self.frame([36, 100]), [line]))

    def test_frame_keeps_native_edges_on_negative_display(self):
        metadata = {"target": "fixture", "captured_at_ms": int(time.time() * 1000)}
        display = ("fixture-display", (-400, 0, 0, 400))
        info = screen_grounding.frame_info(self.frame([]), metadata, (10, 20), display)
        self.assertEqual(info["bounds"], [-400, 0, 0, 400])
        self.assertEqual(screen_grounding.projection_stamp(display, (0,)),
                         ("fixture-display", (-400, 0, 0, 400), (0,)))

    def test_window_change_revokes_old_lease(self):
        listener = Mock()
        listener.start.return_value = True
        listener.rect.return_value = (0, 0, 0, 400, 300)
        with patch.object(viewport_guard, "_make_listener", return_value=listener):
            self.assertIsNotNone(viewport_guard.stamp((10, 20), begin=True))
            self.assertIsNone(viewport_guard.stamp((11, 20)))
            self.assertIsNone(viewport_guard.stamp((10, 20)))
            listener.stop.assert_called_once()

    def test_unavailable_viewport_requires_new_request(self):
        listener = Mock()
        listener.start.return_value = True
        listener.rect.side_effect = [(0, 0, 0, 400, 300), None, (0, 0, 0, 400, 300)]
        with patch.object(viewport_guard, "_make_listener", return_value=listener):
            self.assertIsNotNone(viewport_guard.stamp((10, 20), begin=True))
            self.assertIsNone(viewport_guard.stamp((10, 20)))
            self.assertIsNone(viewport_guard.stamp((10, 20)))
            listener.stop.assert_called_once()
