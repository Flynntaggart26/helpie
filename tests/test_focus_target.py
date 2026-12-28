from __future__ import annotations

from pathlib import Path
import sys
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "core"))
from focus_target import project


class Contract(unittest.TestCase):
    def test_focus_target(self):
        s = {"bounds": (-1600, 0, 0, 900), "region": (-1200, 225, -400, 675)}
        self.assertEqual(project(s, (.5, .5), (7, 7)), (.5, .5))
        self.assertIsNone(project(s, (.5, .5), (7, 8)))

    def test_focus_target_1(self):
        s = {"bounds": (-1600, -100, 0, 800), "region": (-1200, 125, -400, 575)}
        self.assertEqual(project(s, (0, 0), (("left", 7), ("left", 7))), (.25, .25))
        self.assertEqual(project(s, (1, 1), (7, 7)), (.75, .75))

    def test_focus_target_2(self):
        s = {"bounds": (0, 0, 1600, 900), "region": (400, 225, 1200, 675)}
        self.assertIsNone(project(s, (.5, .5), (("screen", 7), ("screen", 8))))
        self.assertIsNone(project(s, (.5, .5), (("screen", 7), ("other", 7))))

    def test_scaled_physical_corners(self):
        for scale in (1, 1.25, 1.5, 2):
            with self.subTest(scale=scale):
                bounds = (-round(1600 * scale), -round(100 * scale), 0, round(800 * scale))
                region = tuple(round(v * scale) for v in (-1200, 125, -400, 575))
                for xy in ((0, 0), (1, 1), (.23, .71)):
                    x, y = project({"bounds": bounds, "region": region}, xy, (7, 7))
                    actual = (bounds[0] + x * (bounds[2] - bounds[0]),
                              bounds[1] + y * (bounds[3] - bounds[1]))
                    expected = (region[0] + xy[0] * (region[2] - region[0]),
                                region[1] + xy[1] * (region[3] - region[1]))
                    self.assertLessEqual(max(abs(a-b) for a,b in zip(actual, expected)), 2)

    def test_invalid_boxes_and_points(self):
        for region in ((0, 0, 0, 5), (-1, 0, 5, 5), (0, 0, 11, 5),
                       (0, 0, float("nan"), 5), (0, 0, float("inf"), 5)):
            self.assertIsNone(project({"bounds": (0, 0, 10, 10), "region": region}, (.5, .5), (7, 7)))
        for xy in ((float("nan"), 0), (-.1, 0), (0, 1.1)):
            self.assertIsNone(project({"bounds": (0, 0, 10, 10), "region": (1, 1, 5, 5)}, xy, (7, 7)))

    def test_capture_failure_has_no_fallback(self):
        import brain
        import scribble
        import server
        import shell

        bounds = (0, 0, 800, 450)
        window = (10, 20)
        display = ("fixture", bounds)
        selection = scribble.ScribbleSession()
        self.addCleanup(selection.cancel)
        # Bind a synthetic closed selection directly, avoiding any input hooks.
        selection.generation = 1
        selection._selection = {"generation": 1, "status": "selected", "bounds": bounds,
                                "region": (200, 100, 400, 200), "window": window,
                                "closed": selection.clock(), "claimed": False}
        app = server.App.__new__(server.App)
        app.scribble = selection
        app.cfg = {"screen_context_consent": True, "companion_live_view_consent": True}
        model = Mock(available=True, provider="ollama")
        with patch.object(brain, "LlmBrain", return_value=model), \
             patch.object(brain.memory, "as_prompt", return_value=""):
            agent = brain.Brain(app.cfg)
        with patch.object(server.actions, "foreground_primary_display", return_value=display), \
             patch.object(server.actions, "foreground_window_identity", return_value=window), \
             patch.object(server.actions, "selected_region_is_owned", return_value=True), \
             patch.object(server.viewport_guard, "stamp", return_value=(0, 0, 0, 800, 450)), \
             patch.object(shell, "live_capture_status", return_value={"companion_active": True}), \
             patch.object(shell, "capture_primary_once", side_effect=RuntimeError("ItemConvertFailed")) as capture, \
             patch.object(brain.actions, "capture_screen_context") as fallback:
            app._bind_scribble_frame(1)
            reply = agent.handle("Solve this", source="companion", selection=selection.claim())
        self.assertIn("trace around one target", reply)
        capture.assert_called_once_with(timeout=4.5)
        fallback.assert_not_called()
        model.vision.assert_not_called()

    def test_brain_maps_once_and_rejects_changed_viewport(self):
        import brain
        import scribble
        import shell
        import time

        bounds = (-1600, 0, 0, 900)
        display = ("left", bounds)
        window = (10, 20)
        viewport = (7, *bounds)
        selection = {"status": "selected", "bounds": bounds,
                     "region": (-1200, 225, -400, 675), "window": window,
                     "crop": b"synthetic", "valid": lambda: True,
                     "frame_info": {"viewport": viewport, "target": "fixture",
                                    "captured_at_ms": int(time.time()*1000)}}
        model = Mock(available=True, provider="ollama")
        model.vision.return_value = ('Answer. [[HELPIE_VISUAL]]'
                                    '{"version":1,"items":[{"kind":"underline",'
                                    '"x1":0,"y1":0.5,"x2":1,"y2":0.5}]}')
        with patch.object(brain, "LlmBrain", return_value=model), \
             patch.object(brain.memory, "as_prompt", return_value=""):
            agent = brain.Brain({"screen_context_consent": True, "companion_live_view_consent": True})
        agent.on_event = Mock()
        with patch.object(brain.actions, "selected_region_is_owned", return_value=True), \
             patch.object(brain.actions, "selected_window_primary_display", return_value=display), \
             patch.object(brain.viewport_guard, "stamp", return_value=viewport) as stamp, \
             patch.object(shell, "live_capture_status", return_value={"companion_active": True}), \
             patch.object(shell, "capture_primary_once") as capture:
            agent.handle("Underline this", source="companion", selection=selection)
            marks = [c.args[0]["items"] for c in agent.on_event.call_args_list
                     if c.args[0].get("type") == "visual_annotations" and c.args[0].get("items")]
            self.assertEqual(len(marks), 1)
            self.assertEqual(tuple(marks[0][0][k] for k in ("x1", "y1", "x2", "y2")),
                             (.25, .5, .75, .5))
            agent.on_event.reset_mock()
            def changed(*args, **kwargs):
                stamp.return_value = (8, *bounds)
                return model.vision.return_value
            model.vision.side_effect = changed
            reply = agent.handle("Underline this", source="companion", selection=selection)
            self.assertIn("Please ask again", reply)
            self.assertFalse(any(c.args[0].get("type") == "visual_annotations"
                                 for c in agent.on_event.call_args_list))
            capture.assert_not_called()
