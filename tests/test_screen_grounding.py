from __future__ import annotations

import json
import sys
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "core"))

import brain
import screen_grounding
import server
import shell
from screen_fixtures import DISPLAY, screen_frame


class PassiveCaptureStatusTests(unittest.TestCase):
    def test_open_and_poll_never_start_or_read_capture(self):
        app = server.App.__new__(server.App)
        app.cfg = {"screen_context_consent": True, "companion_live_view_consent": True}
        app._live_capture_lock = threading.Lock()
        app._live_capture_last_check = 0.0
        app._live_capture_last_stop = 0.0
        app._live_capture_status = {"state": "off", "active": False, "frame_ready": False,
                                    "target": "", "captured_at_ms": ""}
        with patch.object(shell, "live_capture_status", return_value={
                "companion_active": True, "active": False, "frame_ready": False}) as status, \
             patch.object(shell, "start_live_capture") as start, \
             patch.object(shell, "capture_latest_frame") as latest, \
             patch.object(shell, "capture_primary_once", create=True) as once:
            for _ in range(3):
                result = app.overlay_capture_status()
                self.assertFalse(result["frame_ready"])
                self.assertFalse(result["active"])
            status.assert_called()
            start.assert_not_called()
            latest.assert_not_called()
            once.assert_not_called()


class ScreenGroundingTests(unittest.TestCase):
    def setUp(self):
        p = patch.object(brain.viewport_guard, "stamp", return_value=(0, 0, 0, 400, 300))
        p.start()
        self.addCleanup(p.stop)
        self.model = Mock(available=True, provider="ollama")
        with patch.object(brain, "LlmBrain", return_value=self.model), \
             patch.object(brain.memory, "as_prompt", return_value=""):
            self.agent = brain.Brain({"screen_context_consent": True,
                                      "companion_live_view_consent": True})
        self.agent.on_event = Mock()
        for name, value in (("foreground_window_identity", (10, 20)),
                            ("foreground_primary_display", DISPLAY)):
            p = patch.object(brain.actions, name, return_value=value)
            setattr(self, name, p.start())
            self.addCleanup(p.stop)
        p = patch.object(shell, "live_capture_status",
                         return_value={"active": True, "companion_active": True})
        p.start()
        self.addCleanup(p.stop)

    @staticmethod
    def response(items):
        return "Here is the answer. [[HELPIE_VISUAL]]" + json.dumps({"version": 1, "items": items})

    def marks(self):
        return [c.args[0] for c in self.agent.on_event.call_args_list
                if c.args[0].get("type") == "visual_annotations" and c.args[0].get("items")]

    def test_explicit_screen_intent_captures_once_and_ordinary_speech_never_captures(self):
        self.model.vision.return_value = "Screen description."
        self.model.chat.return_value = "Text answer."
        with patch.object(shell, "capture_primary_once", return_value=screen_frame()) as capture:
            for request in ("Hello", "Merhaba", "that was helpful", "ekran çözünürlüğü nedir",
                            "ekran sorunu nedir", "what is screen resolution?",
                            "what was on my screen yesterday?", "what was on my screen earlier?",
                            "draw a graph", "grafik çiz", "I said look at my screen",
                            "I don’t want you to look at my screen", "ekranıma bak demedim",
                            "ekranıma bakmanı istemiyorum"):
                self.agent.handle(request, source="companion")
            capture.assert_not_called()
            for request in ("ekranıma bak", "what is on my screen"):
                self.assertEqual(self.agent.handle(request, source="companion"), "Screen description.")
            self.assertEqual(capture.call_count, 2)

    def test_cancelled_turn_and_unavailable_companion_do_not_capture(self):
        cancelled = threading.Event()
        cancelled.set()
        with patch.object(shell, "capture_primary_once") as capture:
            self.assertIn("cancelled", self.agent.handle(
                "what is on my screen", source="companion", cancel_event=cancelled))
            with patch.object(shell, "live_capture_status", return_value={"companion_active": False}):
                self.assertIn("could not get", self.agent.handle("what is on my screen", source="companion"))
            capture.assert_not_called()
        self.model.vision.assert_not_called()

    def test_cancel_during_capture_does_not_send_or_retry(self):
        cancel = threading.Event()
        def capture_once(**kwargs):
            cancel.set()
            return screen_frame()
        with patch.object(shell, "capture_primary_once", side_effect=capture_once) as capture:
            reply = self.agent.handle("what is on my screen", source="companion", cancel_event=cancel)
        self.assertIn("cancelled", reply)
        capture.assert_called_once_with(timeout=5.0)
        self.model.vision.assert_not_called()
        self.assertFalse(self.marks())

    def test_cancel_during_final_status_check_does_not_send(self):
        cancel = threading.Event()
        def status(**kwargs):
            if status.calls:
                cancel.set()
            status.calls += 1
            return {"companion_active": True}
        status.calls = 0
        with patch.object(shell, "live_capture_status", side_effect=status), \
             patch.object(shell, "capture_primary_once", return_value=screen_frame()) as capture:
            reply = self.agent.handle("what is on my screen", source="companion", cancel_event=cancel)
        self.assertIn("cancelled", reply)
        capture.assert_called_once()
        self.model.vision.assert_not_called()

    def test_failed_capture_never_retries_or_sends(self):
        with patch.object(shell, "capture_primary_once", return_value=None) as capture:
            reply = self.agent.handle("what is on my screen", source="companion")
        self.assertIn("could not get", reply)
        capture.assert_called_once_with(timeout=5.0)
        self.model.vision.assert_not_called()

    def test_stale_plain_screen_frame_never_reaches_model(self):
        image, metadata = screen_frame()
        metadata["captured_at_ms"] = str(int(time.time() * 1000) - 60000)
        with patch.object(shell, "capture_primary_once", return_value=(image, metadata)) as capture:
            reply = self.agent.handle("what is on my screen", source="companion")
        self.assertIn("could not get", reply)
        capture.assert_called_once()
        self.model.vision.assert_not_called()

    def test_turkish_selection_question_is_recognized(self):
        self.assertTrue(brain.selection_applies("bu nedir?"))
        self.assertFalse(brain.selection_applies("bu ekran sorunu nedir?"))

    def test_screen_mentions_and_technical_questions_never_capture(self):
        self.model.chat.return_value = "Text answer."
        with patch.object(shell, "capture_primary_once", return_value=screen_frame()) as capture, \
             patch.object(brain.actions, "capture_screen_context") as chat_capture:
            for source in ("chat", "companion"):
                for request in ("I can see a button on my screen",
                                "what is the resolution on my screen?",
                                "what is the refresh rate on my display?",
                                "I read an article on my screen",
                                "I can see a graph on my screen"):
                    with self.subTest(source=source, request=request):
                        self.agent.handle(request, source=source)
            capture.assert_not_called()
            chat_capture.assert_not_called()
        self.model.vision.assert_not_called()

    def test_window_switch_during_inference_is_rejected_without_recapture(self):
        self.model.vision.return_value = self.response(
            [{"kind": "underline", "x1": .1, "y1": .3, "x2": .5, "y2": .3}])
        def switch_window(*args, **kwargs):
            self.foreground_window_identity.return_value = (11, 20)
            return self.response([{"kind": "underline", "x1": .1, "y1": .3, "x2": .5, "y2": .3}])
        self.model.vision.side_effect = switch_window
        with patch.object(shell, "capture_primary_once", return_value=screen_frame()) as capture:
            reply = self.agent.handle("Underline the equation on my screen", source="companion")
        self.assertIn("Please ask again", reply)
        capture.assert_called_once()
        self.assertFalse(self.marks())

    def test_missing_identity_or_stale_capture_never_reaches_model(self):
        image, meta = screen_frame()
        for window, timestamp in ((None, meta["captured_at_ms"]),
                                  ((10, 20), str(int(time.time() * 1000) - 60000)),
                                  ((10, 20), "")):
            with self.subTest(window=window, timestamp=timestamp):
                self.foreground_window_identity.return_value = window
                with patch.object(shell, "capture_primary_once",
                                  return_value=(image, dict(meta, captured_at_ms=timestamp))):
                    reply = self.agent.handle("Underline the equation on my screen", source="companion")
                self.assertIn("Please ask again", reply)
                self.model.vision.assert_not_called()
                self.assertFalse(self.marks())

    def test_late_response_after_cancel_never_marks(self):
        started, release, cancel = threading.Event(), threading.Event(), threading.Event()
        def delayed(*args, **kwargs):
            started.set()
            release.wait(3)
            return self.response([{"kind": "equation", "x": .2, "y": .4, "text": "x = 2"}])
        self.model.vision.side_effect = delayed
        replies = []
        with patch.object(shell, "capture_primary_once", return_value=screen_frame()) as capture:
            worker = threading.Thread(target=lambda: replies.append(self.agent.handle(
                "Write x = 2 on my screen", source="companion", cancel_event=cancel)))
            worker.start()
            self.assertTrue(started.wait(3))
            cancel.set()
            release.set()
            worker.join(3)
            self.assertFalse(worker.is_alive())
            capture.assert_called_once()
        self.assertEqual(replies, ["Screen request cancelled."])
        self.assertFalse(self.marks())

    def test_standalone_underline_provides_viewport_without_another_capture(self):
        self.model.vision.return_value = self.response(
            [{"kind": "underline", "x1": .1, "y1": .3, "x2": .5, "y2": .3}])
        with patch.object(shell, "capture_primary_once", return_value=screen_frame()) as capture:
            self.agent.handle("Underline the equation on my screen", source="companion")
        capture.assert_called_once()
        self.assertEqual(len(self.marks()), 1)
        self.assertEqual(self.marks()[0]["_viewport"], (0, 0, 0, 400, 300))

    def test_scroll_zoom_or_window_bounds_change_during_inference_drops_marks(self):
        self.model.vision.return_value = self.response(
            [{"kind": "underline", "x1": .1, "y1": .3, "x2": .5, "y2": .3}])
        for changed in ((1, 0, 0, 400, 300), (2, 0, 0, 400, 300), (0, 5, 0, 405, 300), None):
            with self.subTest(changed=changed), \
                 patch.object(brain.viewport_guard, "stamp",
                              side_effect=[(0, 0, 0, 400, 300)] * 3 + [changed]), \
                 patch.object(shell, "capture_primary_once", return_value=screen_frame()) as capture:
                self.agent.on_event.reset_mock()
                reply = self.agent.handle("Underline the equation on my screen", source="companion")
                self.assertIn("Please ask again", reply)
                self.assertFalse(self.marks())
                capture.assert_called_once()

    def test_viewport_invalidation_on_poll_never_recaptures(self):
        image, meta = screen_frame()
        info = screen_grounding.frame_info(image, meta, (10, 20), DISPLAY)
        app = server.App.__new__(server.App)
        app.cfg = {"screen_context_consent": True, "companion_live_view_consent": True}
        app._visual_annotations_lock = threading.Lock()
        app._visual_annotations = {"revision": 0}
        app._latest_visual_answer = {}
        app.set_visual_annotations([{"kind": "pin", "x": .2, "y": .3}], 12000,
                                   frame_info=info, viewport=(0, 0, 0, 400, 300))
        with patch.object(server.actions, "foreground_window_identity", return_value=(10, 20)), \
             patch.object(server.actions, "foreground_primary_display", return_value=DISPLAY), \
             patch.object(brain.viewport_guard, "stamp", side_effect=[
                 (0, 0, 0, 400, 300), (1, 0, 0, 400, 300)]), \
             patch.object(shell, "capture_primary_once") as capture:
            self.assertTrue(app.current_visual_annotations()["items"])
            result = app.current_visual_annotations()
            self.assertFalse(result["items"])
            self.assertTrue(result["invalidated"])
            capture.assert_not_called()

    def test_solution_rejects_display_change_during_inference(self):
        for request, items in (
            ("Solve the question on my screen", [
                {"kind": "underline", "x1": .1, "y1": .3, "x2": .5, "y2": .3},
                {"kind": "equation", "x": .3, "y": .35, "text": "x = 2"}]),
            ("Solve and underline the question on my screen", [
                {"kind": "underline", "x1": .1, "y1": .3, "x2": .5, "y2": .3}]),
        ):
            with self.subTest(request=request):
                self.agent.on_event.reset_mock()
                self.foreground_primary_display.return_value = DISPLAY
                def change_display(*args, **kwargs):
                    self.foreground_primary_display.return_value = ("DISPLAY2", (0, 0, 400, 300))
                    return self.response(items)
                self.model.vision.side_effect = change_display
                with patch.object(shell, "capture_primary_once", return_value=screen_frame()) as capture:
                    reply = self.agent.handle(request, source="companion")
                capture.assert_called_once()
                self.assertIn("Please ask again", reply)
                self.assertFalse(self.marks())

    def test_write_and_equation_requests_reject_unrelated_marks(self):
        wrong_items = [
            {"kind": "pin", "x": .2, "y": .3},
            {"kind": "rect", "x": .2, "y": .3, "width": .2, "height": .2},
            {"kind": "graph", "x": .2, "y": .3, "width": .2, "height": .2, "expression": "2*x"},
        ]
        for request in ("Write hello on my screen", "Ekranıma merhaba yaz",
                        "Write the equation on my screen", "Ekrana denklemi yaz"):
            for item in wrong_items:
                with self.subTest(request=request, kind=item["kind"]):
                    self.agent.on_event.reset_mock()
                    self.model.vision.return_value = self.response([item])
                    with patch.object(shell, "capture_primary_once", return_value=screen_frame()):
                        reply = self.agent.handle(request, source="companion")
                    self.assertIn("reliable mark", reply)
                    self.assertFalse(self.marks())

    def test_bilingual_visual_kinds_and_metadata(self):
        cases = [
            ("Write hello on my screen", "Ekranıma merhaba yaz", {"kind": "equation", "x": .3, "y": .5, "text": "hello"}),
            ("Underline the equation on my screen", "Ekrandaki denklemin altını çiz",
             {"kind": "underline", "x1": .1, "y1": .3, "x2": .5, "y2": .3}),
            ("Write the equation on my screen", "Ekrana denklemi yaz",
             {"kind": "equation", "x": .3, "y": .5, "text": "x = 2"}),
            ("Draw a graph on my screen", "Ekrana grafiğini çiz",
             {"kind": "graph", "x": .2, "y": .3, "width": .4, "height": .4, "expression": "2*x"}),
        ]
        for en, tr, item in cases:
            for request in (en, tr):
                with self.subTest(request=request):
                    self.agent.on_event.reset_mock()
                    self.model.vision.return_value = self.response([item])
                    with patch.object(shell, "capture_primary_once", return_value=screen_frame()):
                        self.agent.handle(request, source="companion")
                    event = self.marks()[0]
                    self.assertEqual(event["items"][0]["kind"], item["kind"])
                    self.assertEqual(event["_frame_info"]["window"], [10, 20])
                    self.assertEqual(event["_frame_info"]["bounds"], [0, 0, 400, 300])
                    self.assertEqual(event["_frame_info"]["width"], 400)

    def test_malformed_marks_and_image_incompatible_provider_do_not_mark(self):
        for reply in (self.response([{"kind": "underline", "x1": -1, "y1": .3, "x2": .5, "y2": .3}]),
                      "Answer. [[HELPIE_VISUAL]]not-json", None):
            with self.subTest(reply=reply):
                self.model.vision.return_value = reply
                with patch.object(shell, "capture_primary_once", return_value=screen_frame()):
                    result = self.agent.handle("Underline the equation on my screen", source="companion")
                self.assertTrue("reliable mark" in result or "supports images" in result)
                self.assertFalse(self.marks())

    def test_no_consent_never_captures_or_sends(self):
        self.agent.cfg["screen_context_consent"] = False
        with patch.object(shell, "capture_primary_once") as capture:
            self.agent.handle("Underline the equation on my screen", source="companion")
        capture.assert_not_called()
        self.model.vision.assert_not_called()

    def test_server_poll_never_captures_and_hides_on_window_change(self):
        image, meta = screen_frame()
        info = screen_grounding.frame_info(image, meta, (10, 20), DISPLAY)
        app = server.App.__new__(server.App)
        app.cfg = {"screen_context_consent": True, "companion_live_view_consent": True}
        app._visual_annotations_lock = threading.Lock()
        app._visual_annotations = {"revision": 0}
        app._latest_visual_answer = {}
        app.set_visual_annotations([{"kind": "pin", "x": .2, "y": .3}], 12000,
                                   frame_info=info, signature=screen_grounding.fingerprint(image))
        with patch.object(shell, "capture_latest_frame") as legacy, \
             patch.object(shell, "capture_primary_once") as capture, \
             patch.object(server.actions, "foreground_window_identity", side_effect=[(10, 20), (11, 20)]), \
             patch.object(server.actions, "foreground_primary_display", return_value=DISPLAY):
            self.assertTrue(app.current_visual_annotations()["items"])
            self.assertEqual(app.current_visual_annotations()["items"], [])
            legacy.assert_not_called()
            capture.assert_not_called()


if __name__ == "__main__":
    unittest.main()
