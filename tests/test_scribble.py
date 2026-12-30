from __future__ import annotations

from io import BytesIO
from contextlib import nullcontext
import math
from pathlib import Path
import sys
import threading
import time
import unittest
from unittest.mock import Mock, patch

from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "core"))
import brain
import scribble
import server
import shell

BOUNDS = (0, 0, 800, 450)
WINDOW = (10, 20)
DISPLAY = ("fixture", BOUNDS)


def loop(turns=1):
    return [(round(400 + 95 * math.cos(math.tau * turns * i / 80)),
             round(130 + 28 * math.sin(math.tau * turns * i / 80))) for i in range(81)]


def frame():
    out = BytesIO()
    Image.new("RGB", (800, 450), "white").save(out, "PNG")
    return out.getvalue(), {"target": "fixture", "captured_at_ms": str(int(time.time()*1000))}


class GestureTests(unittest.TestCase):
    def setUp(self):
        self.now = 100.0
        self.session = scribble.ScribbleSession(lambda: self.now)
        self.addCleanup(self.session.cancel)

    def draw(self):
        events = []
        for point in loop():
            state = self.session.sample(point, BOUNDS, True, window=WINDOW)
            if state["completed_generation"] is not None:
                events.append(state["completed_generation"])
            self.now += .015
        return events

    def test_shortcut_accepts_ctrl_h_or_ctrl_alt_space(self):
        def chord(keys):
            return server.App._selection_chord(lambda key: 0x8000 if key in keys else 0)
        self.assertTrue(chord({0x11, 0xA4, 0x20}))
        self.assertTrue(chord({0x11, 0x48}))
        for keys in ({0x11, 0xA4}, {0x11, 0xA4, 0x78}, {0x11, 0xA5, 0x20},
                     {0x11, 0xA4, 0xA5, 0x20}, {0x11, 0xA5, 0x48}):
            self.assertFalse(chord(keys))

    def test_closes_while_held_once_and_fades(self):
        events = self.draw()
        self.assertEqual(len(events), 1)
        self.now += 2
        state = self.session.sample(loop()[-1], None, False)
        self.assertFalse(state["points"])
        self.assertEqual(state["opacity"], 0)
        self.assertIsNotNone(self.session.selection_for_binding(events[0]))

    def test_invalid_geometry_never_completes(self):
        self.assertIsNone(scribble.region_from_stroke(loop(2), BOUNDS))
        for change in ("window", "bounds", "escape", "shortcut", "timeout"):
            with self.subTest(change=change):
                self.session.cancel()
                self.session.sample(loop()[0], BOUNDS, True, window=WINDOW)
                if change == "timeout":
                    self.now += scribble.STROKE_SECONDS + 1
                for point in loop()[1:]:
                    state = self.session.sample(point, (800, 0, 1600, 450) if change == "bounds" else BOUNDS,
                                                True, escape=change == "escape",
                                                shortcut=change == "shortcut",
                                                window=(11, 20) if change == "window" else WINDOW)
                    self.assertIsNone(state["completed_generation"])

    def test_pending_claim_waits_and_expiry_discards(self):
        generation = self.draw()[0]
        result = []
        worker = threading.Thread(target=lambda: result.append(self.session.claim()))
        worker.start()
        self.session.bind_capture(generation, b"crop", {"target": "fixture"})
        worker.join(2)
        self.assertFalse(worker.is_alive())
        self.assertTrue(result[0]["valid"]())
        duplicate = self.session.claim()
        self.assertEqual(duplicate["status"], "invalid")
        self.session.finish(duplicate)
        self.assertTrue(result[0]["valid"]())
        self.now += 31
        self.assertFalse(result[0]["valid"]())
        self.assertIsNone(self.session._selection)

    def test_new_stationary_hold_cannot_claim_previous_crop(self):
        generation = self.draw()[0]
        self.session.bind_capture(generation, b"crop", {"target": "fixture"})
        self.session.sample(loop()[-1], None, False)
        self.assertTrue(self.session.valid(generation))
        self.session.sample((100, 100), BOUNDS, True, window=WINDOW)
        self.assertFalse(self.session.valid(generation))
        self.assertIsNone(self.session.claim())

    def test_released_invalid_stroke_blocks_explicit_screen_capture(self):
        self.session.sample((100, 100), BOUNDS, True, window=WINDOW)
        self.session.sample((160, 100), BOUNDS, True, window=WINDOW)
        self.session.sample((160, 100), None, False)
        selection = self.session.claim()
        self.assertEqual(selection["status"], "invalid")
        model = Mock(available=True, provider="ollama")
        with patch.object(brain, "LlmBrain", return_value=model), patch.object(brain.memory, "as_prompt", return_value=""):
            agent = brain.Brain({"screen_context_consent": True, "companion_live_view_consent": True})
        with patch.object(shell, "capture_primary_once") as capture:
            agent.handle("Explain the equation on my screen", source="companion", selection=selection)
            capture.assert_not_called()
            model.vision.assert_not_called()
        self.session.cancel()
        self.session.sample((100, 100), BOUNDS, True, window=WINDOW)
        self.session.sample((100, 100), None, False)
        self.assertIsNone(self.session.claim())
        self.session.sample((100, 100), None, False)
        self.assertIsNone(self.session.claim())

    def test_invalid_trail_fades_and_cursor_motion_keeps_selection(self):
        self.session.sample((100, 100), BOUNDS, True, window=WINDOW)
        self.session.sample((140, 120), BOUNDS, True, window=WINDOW)
        state = self.session.sample((140, 120), None, False)
        self.assertTrue(state["points"])
        self.now += 1
        state = self.session.sample((140, 120), None, False)
        self.assertAlmostEqual(state["opacity"], .5)
        self.now += 1
        self.assertFalse(self.session.sample((140, 120), None, False)["points"])
        self.session.cancel()
        generation = self.draw()[0]
        self.session.bind_capture(generation, b"crop", {"target": "fixture"})
        state = self.session.sample((400, 130), BOUNDS, True, window=WINDOW)
        self.assertEqual(state["status"], "selected")
        self.assertTrue(self.session.valid(generation))
        self.assertEqual(self.session.claim()["status"], "selected")

    def test_slow_loop_can_take_more_than_four_seconds(self):
        generations = []
        for point in loop():
            state = self.session.sample(point, BOUNDS, True, window=WINDOW)
            if state["completed_generation"] is not None:
                generations.append(state["completed_generation"])
            self.now += .08
        self.assertEqual(len(generations), 1)

    def test_capture_checks_ownership_consent_and_never_retries(self):
        app = server.App.__new__(server.App)
        app.scribble = self.session
        app.cfg = {"screen_context_consent": True, "companion_live_view_consent": True}
        generation = self.draw()[0]
        with patch.object(server.actions, "foreground_primary_display", return_value=DISPLAY), \
             patch.object(server.viewport_guard, "stamp", return_value=(0, 0, 0, 800, 450)), \
             patch.object(server.actions, "foreground_window_identity", return_value=WINDOW), \
             patch.object(server.actions, "selected_region_is_owned", return_value=True) as owned, \
             patch.object(shell, "live_capture_status", return_value={"companion_active": True}), \
             patch.object(shell, "capture_primary_once", return_value=frame()) as capture:
            def changed(*args, **kwargs):
                owned.return_value = False
                return frame()
            capture.side_effect = changed
            app._bind_scribble_frame(generation)
            capture.assert_called_once()
            self.assertEqual(self.session.sample(loop()[-1], BOUNDS, True, window=WINDOW)["status"], "capture_failed")
            self.assertEqual(self.session.claim()["status"], "invalid")
        self.session.cancel()
        generation = self.draw()[0]
        app.cfg["screen_context_consent"] = False
        with patch.object(shell, "capture_primary_once") as capture:
            app._bind_scribble_frame(generation)
            capture.assert_not_called()

    def test_selection_uses_only_bound_crop_without_recapture(self):
        generation = self.draw()[0]
        selection = self.session.selection_for_binding(generation)
        image, metadata = frame()
        crop = scribble.crop_frame(image, selection, BOUNDS)
        info = brain.screen_grounding.frame_info(image, metadata, WINDOW, DISPLAY)
        info["viewport"] = (0, 0, 0, 800, 450)
        self.session.bind_capture(generation, crop, info)
        selection = self.session.claim()
        model = Mock(available=True, provider="ollama")
        model.vision.return_value = "A selected area."
        with patch.object(brain, "LlmBrain", return_value=model), patch.object(brain.memory, "as_prompt", return_value=""):
            agent = brain.Brain({"screen_context_consent": True, "companion_live_view_consent": True})
        with patch.object(brain.actions, "selected_region_is_owned", return_value=True), \
             patch.object(brain.viewport_guard, "stamp", return_value=(0, 0, 0, 800, 450)), \
             patch.object(brain.actions, "selected_window_primary_display", return_value=DISPLAY), \
             patch.object(shell, "live_capture_status", return_value={"companion_active": True}), \
             patch.object(shell, "capture_primary_once") as capture:
            self.assertIn("selected area", agent.handle("What is this?", source="companion", selection=selection))
            capture.assert_not_called()
            self.assertEqual(model.vision.call_args.args[1], crop)
            self.session.cancel()
            model.vision.reset_mock()
            agent.handle("What is this?", source="companion", selection=selection)
            capture.assert_not_called()
            model.vision.assert_not_called()

    def test_drawn_region_reaches_reply_and_opens_a_paper_card(self):
        import test_lesson_session
        test_lesson_session.LessonIntegration.setUp(self)
        generation = self.draw()[0]
        selected = self.session.selection_for_binding(generation)
        image, metadata = frame()
        crop = scribble.crop_frame(image, selected, BOUNDS)
        info = brain.screen_grounding.frame_info(image, metadata, WINDOW, DISPLAY)
        self.session.bind_capture(generation, crop, info)
        self.app.scribble = self.session
        self.app._turns_lock = threading.Lock()
        self.app._active_turns = set()
        self.app.brain.handle.return_value = "The answer is 42."
        self.app.reply("Why is the answer 42?", source="companion")
        selection = self.app.brain.handle.call_args.kwargs["selection"]
        self.assertEqual(selection["crop"], crop)
        requests = [c.args[0] for c in server.desktop_shell.request.call_args_list]
        self.assertTrue(any(action.startswith("card-open-") for action in requests))

    def test_failed_paper_open_is_reported(self):
        import test_lesson_session
        test_lesson_session.LessonIntegration.setUp(self)
        self.app.brain.handle.return_value = "The answer is 42."
        with patch.object(self.app, "present_card", return_value=False):
            result = self.app._reply_turn("Explain it", "companion", threading.Event(),
                                          {"status": "selected", "crop": b"fixture"})
        self.assertIn("could not open the desktop note", result)

    def test_draw_request_with_selected_region_uses_vision_path(self):
        import test_lesson_session
        test_lesson_session.LessonIntegration.setUp(self)
        self.app.brain.handle.return_value = "A diagram of the selected object."
        selection = {"status": "selected", "crop": b"fixture"}
        with patch.object(server, "generate_paper_scene") as text_only:
            self.app._reply_turn("Draw a 3D model of this", "companion",
                                 threading.Event(), selection)
        text_only.assert_not_called()
        self.assertIs(self.app.brain.handle.call_args.kwargs["selection"], selection)

    def test_selected_3d_request_uses_grounded_description(self):
        import test_lesson_session
        test_lesson_session.LessonIntegration.setUp(self)
        self.app.brain.handle.return_value = "A blue cube with six faces."
        selected = {"status": "selected", "crop": b"fixture", "valid": lambda: True}
        with patch.object(server, "generate_paper_scene", return_value=("Cube", [{"kind": "scene3d", "scene": {}}])) as generator, \
             patch.object(self.app, "present_card", return_value=True) as card:
            self.app._reply_turn("Draw a 3D model of this", "companion", threading.Event(), selected)
        self.assertIn("blue cube", generator.call_args.args[1])
        self.assertEqual(card.call_args.args[2][0]["kind"], "scene3d")


if __name__ == "__main__":
    unittest.main()

class SelectedWindowFocusTests(unittest.TestCase):
    def test_hit_test_rejects_mixed_roots_and_z_order_rejects_occlusion(self):
        actions = brain.actions
        def rect(hwnd, pointer):
            bounds = {10: (0, 0, 400, 300), 11: (40, 40, 45, 45),
                      99: (0, 0, 400, 300)}[hwnd]
            pointer._obj.left, pointer._obj.top, pointer._obj.right, pointer._obj.bottom = bounds
            return True
        with patch.object(actions, "selected_window_is_available", return_value=True), \
             patch.object(actions, "physical_display_coordinates", return_value=nullcontext(True)), \
             patch.object(actions, "_is_own_overlay", side_effect=lambda h, _p: h == 99), \
             patch.object(actions._user32, "IsIconic", return_value=False), \
             patch.object(actions._user32, "IsWindowVisible", return_value=True), \
             patch.object(actions._user32, "WindowFromPoint", return_value=10) as hit, \
             patch.object(actions._user32, "GetAncestor", side_effect=lambda h, _flag: h), \
             patch.object(actions._user32, "GetTopWindow", return_value=99), \
             patch.object(actions._user32, "GetWindow", side_effect=lambda h, _flag: {99: 10, 11: 10, 10: None}[h]) as next_window, \
             patch.object(actions._user32, "GetWindowRect", side_effect=rect):
            self.assertTrue(actions.selected_region_is_owned(WINDOW, (20, 20, 100, 80)))
            hit.side_effect = lambda p: 11 if p.x == 60 and p.y == 50 else 10
            self.assertFalse(actions.selected_region_is_owned(WINDOW, (20, 20, 100, 80)))
            hit.side_effect = None
            next_window.side_effect = lambda h, _flag: {99: 11, 11: 10, 10: None}[h]
            self.assertFalse(actions.selected_region_is_owned(WINDOW, (20, 20, 100, 80)))

    def test_region_must_be_fully_inside_unoccluded_target(self):
        owns = brain.actions.region_belongs_to_window
        target = (10, (0, 0, 400, 300), False)
        self.assertTrue(owns((20, 20, 100, 80), 10, [target]))
        self.assertFalse(owns((20, 20, 410, 80), 10, [target]))
        self.assertFalse(owns((20, 20, 100, 80), 10, [(11, (95, 50, 120, 100), False), target]))
        self.assertFalse(owns((20, 20, 100, 80), 10, [(11, (40, 40, 45, 45), False), target]))
        self.assertTrue(owns((20, 20, 100, 80), 10, [(11, (40, 40, 45, 45), True), target]))
        self.assertTrue(owns((20, 20, 100, 80), 10, [(11, (120, 40, 145, 45), False), target]))
        self.assertFalse(owns((20, 20, 100, 80), 10, []))

    def test_only_own_chat_may_take_focus(self):
        actions = brain.actions
        def title(_hwnd, buffer, _length):
            buffer.value = "Helpie Chat"
            return len(buffer.value)
        with patch.object(actions._user32, "IsWindowVisible", return_value=True), \
             patch.object(actions, "_window_pid", return_value=20), \
             patch.object(actions, "foreground_window_identity", return_value=(30, 40)) as foreground, \
             patch.object(actions._user32, "GetWindowTextW", side_effect=title), \
             patch.dict("os.environ", {"HELPIE_SHELL_PID": "40"}):
            self.assertTrue(actions.selected_window_is_available(WINDOW))
            foreground.return_value = (30, 41)
            self.assertFalse(actions.selected_window_is_available(WINDOW))
            foreground.return_value = WINDOW
            self.assertTrue(actions.selected_window_is_available(WINDOW))
            foreground.return_value = (30, 40)
            with patch.object(actions, "_window_pid", return_value=21):
                self.assertFalse(actions.selected_window_is_available(WINDOW))
            with patch.object(actions._user32, "GetWindowTextW", return_value=0):
                self.assertFalse(actions.selected_window_is_available(WINDOW))


if __name__ == "__main__":
    unittest.main()
