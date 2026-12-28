from __future__ import annotations

import sys
import json
import threading
import tempfile
import types
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "core"))

import brain
import shell
from screen_fixtures import DISPLAY, screen_frame


class ApprovalIntegrationTests(unittest.TestCase):
    def setUp(self) -> None:
        viewport = patch.object(brain.viewport_guard, "stamp", return_value=(0, 0, 0, 400, 300))
        viewport.start()
        self.addCleanup(viewport.stop)
        display = patch.object(brain.actions, "foreground_primary_display", return_value=DISPLAY)
        display.start()
        self.addCleanup(display.stop)
        self.llm = Mock()
        self.llm.available = True
        self.llm.chat.return_value = '[[ACTION]] {"name":"open_app","args":{"app":"Calculator"}}'
        with patch.object(brain, "LlmBrain", return_value=self.llm), \
             patch.object(brain.memory, "as_prompt", return_value=""):
            self.agent = brain.Brain({})
        self.agent._dispatch_plugin_command = Mock(return_value="")
        self.audit = patch.object(brain.audit, "log")
        self.audit.start()
        self.addCleanup(self.audit.stop)
        self.dispatch = patch.object(self.agent, "_dispatch", return_value="Opened.")
        self.action = self.dispatch.start()
        self.addCleanup(self.dispatch.stop)

    def test_selected_right_equation_slope_maps_minus_sign(self):
        from io import BytesIO
        from PIL import Image, ImageDraw, ImageFont
        import screen_grounding
        import scribble

        frame = Image.new("RGB", (400, 300), "white")
        draw = ImageDraw.Draw(frame)
        font = ImageFont.load_default(size=18)
        draw.text((12, 80), "y = 2x + 1", font=font, fill="black")
        box = draw.textbbox((210, 80), "y = -3x + 4", font=font)
        draw.text((210, 80), "y = -3x + 4", font=font, fill="black")
        out = BytesIO()
        frame.save(out, "PNG")
        _, meta = screen_frame()
        selection = {"status": "selected", "window": (10, 20), "bounds": DISPLAY[1],
                     "region": (100, 50, 390, 200), "valid": lambda: True}
        selection["crop"] = scribble.crop_frame(out.getvalue(), selection, DISPLAY[1])
        selection["frame_info"] = screen_grounding.frame_info(out.getvalue(), meta, (10, 20), DISPLAY)
        selection["frame_info"]["viewport"] = (0, 0, 0, 400, 300)
        line = {"kind": "underline", "x1": (box[0]-100)/290, "x2": (box[2]-100)/290,
                "y1": (box[3]-50)/150, "y2": (box[3]-50)/150}
        self.llm.vision.return_value = ("The slope is -3. [[HELPIE_VISUAL]]" +
            json.dumps({"version": 1, "items": [line, {"kind": "equation", "x": .1,
                                                       "y": .7, "text": "slope = -3"}]}))
        self.agent.cfg.update(screen_context_consent=True, companion_live_view_consent=True)
        self.llm.provider = "ollama"
        self.agent.on_event = Mock()
        with patch.object(brain.actions, "selected_region_is_owned", return_value=True), \
             patch.object(brain.actions, "selected_window_primary_display", return_value=DISPLAY), \
             patch.object(shell, "live_capture_status", return_value={"companion_active": True}), \
             patch.object(shell, "capture_primary_once") as capture:
            answer = self.agent.handle("What is the slope?", source="companion", selection=selection)
        self.assertIn("-3", answer)
        capture.assert_not_called()
        mark = next(c.args[0] for c in self.agent.on_event.call_args_list
                    if c.args[0].get("type") == "visual_annotations")["items"][0]
        minus = draw.textlength("y = ", font=font) + 210
        self.assertLessEqual(mark["x1"] * 400, minus)
        self.assertGreaterEqual(mark["x2"] * 400, minus + draw.textlength("-", font=font))
        self.assertGreater(mark["y1"] * 300, box[3])

    def test_connected_search_and_confirmed_browser_open(self) -> None:
        github, notion = Mock(enabled=True, reviewed=True), Mock(enabled=False, reviewed=True)
        url = "https://github.com/example/design"
        github.instance.search_links.return_value = [("example/design", url, "Design notes")]
        app = Mock()
        app.plugins.plugins = {"github": github, "notion": notion}
        app.history.current = "first"
        self.agent._app = app
        reply = self.agent.handle("bağlı uygulamalarda tasarım ara")
        self.assertIn("1. [github] example/design", reply)
        github.instance.search_links.assert_called_once()
        self.assertEqual(github.instance.search_links.call_args.args, ("tasarım",))
        self.assertEqual(github.instance.search_links.call_args.kwargs["settings"], {})
        notion.instance.search_links.assert_not_called()
        app.history.current = "other"
        self.assertIn("latest", self.agent.handle("open result 1"))
        app.history.current = "first"
        self.assertIn(url, self.agent.handle("1. sonucu tarayıcıda aç"))
        self.action.assert_not_called()
        self.agent.handle("evet")
        self.action.assert_called_once_with("open_url", {"url": url}, confirmed=True)

    @patch.object(brain.actions, "foreground_window_identity", return_value=(10, 20))
    def test_companion_screen_solution_requests_and_renders_visual_answer(self, foreground) -> None:
        self.agent.cfg.update(screen_context_consent=True, companion_live_view_consent=True)
        self.llm.provider = "gemini"
        items = [{"kind": "underline", "x1": 0.1, "y1": 0.3, "x2": 0.8, "y2": 0.3},
                 {"kind": "equation", "x": 0.1, "y": 0.6, "text": "x = 2"}]
        self.llm.vision.return_value = ("The answer is two. [[HELPIE_VISUAL]]```json\n"
                                        + json.dumps({"version": 1, "items": items}) + "\n```")
        self.agent.on_event = Mock()
        with patch.object(shell, "capture_primary_once", return_value=screen_frame()) as capture, \
             patch.object(shell, "live_capture_status", return_value={"active": True, "companion_active": True}):
            reply = self.agent.handle("soruyu çöz", source="companion")
        self.assertEqual(reply, "The answer is two. This answer could not be verified locally.")
        capture.assert_called_once_with(timeout=5.0)
        self.llm.chat.assert_not_called()
        self.assertTrue(self.llm.vision.call_args.kwargs["annotate"])
        events = [call.args[0] for call in self.agent.on_event.call_args_list]
        visual = next(event for event in events if event.get("type") == "visual_annotations")
        self.assertEqual([item["kind"] for item in visual["items"]], ["underline"])

    def test_chat_screen_writing_refers_to_companion_without_capture(self) -> None:
        with patch.object(brain.actions, "capture_screen_context") as capture:
            reply = self.agent.handle("Ekranıma merhaba yazar mısın?", source="chat")
        self.assertIn("companion", reply)
        capture.assert_not_called()
        self.llm.vision.assert_not_called()

    @patch.object(brain.actions, "foreground_window_identity", return_value=(10, 20))
    def test_circle_reading_and_marking_route_by_intent(self, foreground) -> None:
        self.agent.cfg.update(screen_context_consent=True, companion_live_view_consent=True)
        self.llm.provider = "ollama"
        self.llm.vision.return_value = "A warning."
        frame = screen_frame()
        with patch.object(shell, "capture_primary_once", return_value=frame), \
             patch.object(shell, "live_capture_status", return_value={"active": True, "companion_active": True}), \
             patch.object(brain.actions, "capture_screen_context", return_value=frame) as chat_capture:
            for request in ("what does the circle on my screen mean?", "ekrandaki çember ne demek",
                            "please explain the circle on my screen", "ekrandaki çemberi açıkla"):
                for source in ("chat", "companion"):
                    with self.subTest(request=request, source=source):
                        self.assertEqual(self.agent.handle(request, source=source), "A warning.")
                        self.assertFalse(self.llm.vision.call_args.kwargs["annotate"])
            for request in ("circle the error on my screen", "ekrandaki hatayı daire içine al",
                            "ekrandaki hatayı daire içine alır mısın?"):
                with self.subTest(request=request):
                    self.assertIn("companion", self.agent.handle(request, source="chat"))
                    self.assertIn("could not place a reliable mark", self.agent.handle(request, source="companion"))
                    self.assertTrue(self.llm.vision.call_args.kwargs["annotate"])
            self.assertEqual(chat_capture.call_count, 4)

    def test_circle_requests_do_not_bypass_screen_consent(self) -> None:
        with patch.object(shell, "capture_primary_once") as companion_capture, \
             patch.object(brain.actions, "capture_screen_context") as chat_capture:
            for request in ("what does the circle on my screen mean?", "ekrandaki hatayı daire içine al"):
                for source in ("chat", "companion"):
                    self.agent.handle(request, source=source, allow_screen_capture=False)
            companion_capture.assert_not_called()
            chat_capture.assert_not_called()
            self.llm.vision.assert_not_called()

    def test_visual_commands_without_screen_reference_do_not_capture(self) -> None:
        self.agent.cfg.update(screen_context_consent=True, companion_live_view_consent=True)
        self.llm.chat.return_value = "Text answer."
        with patch.object(shell, "capture_primary_once") as companion_capture, \
             patch.object(brain.actions, "capture_screen_context") as chat_capture:
            for request in ("circle the error", "underline this sentence",
                            "mark the correct answer", "highlight the difference between a button and a checkbox",
                            "circle the word button in this sentence", "şu cümledeki buton kelimesini işaretle"):
                for source in ("chat", "companion"):
                    with self.subTest(request=request, source=source):
                        self.agent.handle(request, source=source)
            companion_capture.assert_not_called()
            chat_capture.assert_not_called()
            self.llm.vision.assert_not_called()

    @patch.object(brain.actions, "foreground_window_identity", return_value=(10, 20))
    def test_companion_interface_marks_use_visible_context(self, foreground) -> None:
        self.agent.cfg.update(screen_context_consent=True, companion_live_view_consent=True)
        self.llm.provider = "ollama"
        self.llm.vision.return_value = "Done."
        frame = screen_frame()
        with patch.object(shell, "capture_primary_once", return_value=frame) as capture, \
             patch.object(shell, "live_capture_status", return_value={"active": True, "companion_active": True}), \
             patch.object(brain.actions, "capture_screen_context") as chat_capture:
            for request in ("Highlight the red button", "Şu butonu işaretle"):
                with self.subTest(request=request):
                    self.assertIn("companion", self.agent.handle(request, source="chat"))
                    self.assertIn("could not place a reliable mark", self.agent.handle(request, source="companion"))
                    self.assertTrue(self.llm.vision.call_args.kwargs["annotate"])
            self.assertEqual(capture.call_count, 2)
            chat_capture.assert_not_called()

    def test_screen_settings_questions_do_not_capture(self) -> None:
        self.agent.cfg.update(screen_context_consent=True, companion_live_view_consent=True)
        with patch.object(shell, "capture_primary_once") as companion_capture, \
             patch.object(brain.actions, "capture_screen_context") as chat_capture:
            for request in ("what is screen resolution?", "explain screen time",
                            "what is the screen resolution?", "ekran çözünürlüğü nedir?"):
                for source in ("chat", "companion"):
                    self.agent.handle(request, source=source)
            companion_capture.assert_not_called()
            chat_capture.assert_not_called()

    def test_screen_writing_uses_fresh_frame_and_drops_marks_after_window_change(self) -> None:
        self.agent.cfg.update(screen_context_consent=True, companion_live_view_consent=True)
        self.llm.provider = "gemini"
        self.llm.vision.return_value = ('Hello. [[HELPIE_VISUAL]]'
            '{"version":1,"items":[{"kind":"equation","x":0.2,"y":0.3,"text":"Hello"}]}')
        self.agent.on_event = Mock()
        with patch.object(brain.actions, "foreground_window_identity", return_value=(10, 20)) as foreground, \
             patch.object(shell, "capture_primary_once", return_value=screen_frame()) as capture, \
             patch.object(shell, "live_capture_status", return_value={"active": True, "companion_active": True}):
            def change_window(*args, **kwargs):
                foreground.return_value = (11, 20)
                return 'Hello. [[HELPIE_VISUAL]]{"version":1,"items":[{"kind":"equation","x":0.2,"y":0.3,"text":"Hello"}]}'
            self.llm.vision.side_effect = change_window
            self.assertIn("Please ask again", self.agent.handle("Ekranıma merhaba yaz", source="companion"))
        capture.assert_called_once_with(timeout=5.0)
        self.assertTrue(self.llm.vision.call_args.kwargs["annotate"])
        self.assertFalse(any(c.args[0].get("type") == "visual_annotations" for c in self.agent.on_event.call_args_list))

    def test_vague_question_does_not_capture_a_companion_frame(self) -> None:
        with patch.object(shell, "capture_primary_once") as capture:
            self.agent.handle("bu soruyu çöz", source="companion")
        capture.assert_not_called()
        self.llm.vision.assert_not_called()

    @patch.object(brain.actions, "foreground_window_identity", return_value=(10, 20))
    def test_walkthrough_uses_fresh_frames_and_forgets_finished_goal(self, foreground) -> None:
        self.agent.cfg.update(screen_context_consent=True, companion_live_view_consent=True)
        self.llm.provider = "ollama"
        for app, start, follow in [("Editor", "Nereye tıklayayım?", "Yaptım, şimdi?"),
                                   ("Spreadsheet", "Where should I click?", "Next step")]:
            self.llm.vision.reset_mock()
            self.llm.vision.side_effect = ["Choose File.", "Choose New.", "Choose Blank."]
            frames = [screen_frame(f"{app}-{i}") for i in range(3)]
            with patch.object(shell, "capture_primary_once", side_effect=frames) as capture, \
                 patch.object(shell, "live_capture_status", return_value={"active": True, "companion_active": True}):
                for command in (start, follow, follow):
                    self.agent.handle(command, source="companion")
                foreground.return_value = (11, 20)
                self.assertIn("Return to", self.agent.handle(follow, source="companion"))
                foreground.return_value = (10, 20)
                self.assertEqual(self.agent.handle("bitir", source="companion"), "Walkthrough ended.")
                self.assertEqual(capture.call_count, 3)
                self.assertTrue(all(call.kwargs["timeout"] == 5.0 for call in capture.call_args_list))
            calls = self.llm.vision.call_args_list
            self.assertEqual([c.args[1] for c in calls], [f[0] for f in frames])
            self.assertIn("Choose New.", calls[-1].args[0])
            self.assertTrue(all(c.kwargs["annotate"] for c in calls))
            self.assertIsNone(self.agent._guide)

    @patch.object(brain.actions, "foreground_window_identity", return_value=(10, 20))
    def test_desktop_tour_uses_observed_subject_for_followup(self, foreground) -> None:
        self.agent.cfg.update(screen_context_consent=True, companion_live_view_consent=True)
        self.llm.provider = "ollama"
        self.llm.vision.side_effect = ["A lighthouse stands by the water.", "Its beam guides ships."]
        with patch.object(shell, "capture_primary_once", return_value=screen_frame()) as capture, \
             patch.object(shell, "live_capture_status", return_value={"active": True, "companion_active": True}):
            self.agent.handle("Masaüstümü tanıt", source="companion")
            self.agent.handle("Bunu biraz daha aç", source="companion")
            self.assertEqual(capture.call_count, 2)
            self.assertTrue(all(c.kwargs["timeout"] == 5.0 for c in capture.call_args_list))
            self.assertIn("lighthouse", self.llm.vision.call_args.args[0])
            self.assertTrue(self.llm.vision.call_args.kwargs["annotate"])
            self.agent.handle("bitir", source="companion")
            self.assertFalse(self.agent.can_continue_guide())

    def test_approval_executes_once_and_cancel_prevents_execution(self) -> None:
        self.assertIn("Calculator", self.agent.handle("explain quantum theory"))
        self.action.assert_not_called()
        self.assertEqual(self.agent.handle("yes"), "Opened.")
        self.action.assert_called_once_with("open_app", {"app": "Calculator"})
        self.agent.handle("explain quantum theory")
        self.assertIn("cancelled", self.agent.handle("no").lower())
        self.action.assert_called_once()

    def test_expired_proposal_is_not_executed(self) -> None:
        with patch.object(brain.time, "monotonic", return_value=100):
            self.agent.handle("explain quantum theory")
        with patch.object(brain.time, "monotonic", return_value=161):
            self.assertIn("expired", self.agent.handle("yes").lower())
        self.action.assert_not_called()

    def test_cancel_invalidates_a_delayed_model_response(self) -> None:
        started, release = threading.Event(), threading.Event()
        def delayed(_prompt: str) -> str:
            started.set()
            if not release.wait(3):
                raise RuntimeError("test did not release model")
            return '[[ACTION]] {"name":"open_app","args":{"app":"Calculator"}}'
        self.llm.chat.side_effect = delayed
        replies = []
        worker = threading.Thread(target=lambda: replies.append(self.agent.handle("explain quantum theory")))
        worker.start()
        try:
            self.assertTrue(started.wait(2))
            self.agent.cancel_model_proposal()
        finally:
            release.set()
            worker.join(3)
        self.assertFalse(worker.is_alive())
        self.assertIn("cancelled", replies[0].lower())
        self.assertIsNone(self.agent._model_proposal)
        self.action.assert_not_called()

    def test_stop_after_approval_before_dispatch_prevents_action(self) -> None:
        self.agent.handle("restart computer")
        cancel = threading.Event()
        def log(title, *_args, **_kwargs):
            if title == "Pending action approved":
                cancel.set()
                self.agent.cancel_model_proposal()
        with patch.object(brain.audit, "log", side_effect=log):
            reply = self.agent.handle("yes", cancel_event=cancel)
        self.assertIn("cancelled", reply.lower())
        self.action.assert_not_called()

    def test_stop_during_screen_picker_prevents_provider_transfer(self) -> None:
        self.agent.cfg["screen_context_consent"] = True
        self.agent.llm.vision = Mock()
        started, release, cancelled = threading.Event(), threading.Event(), threading.Event()
        def capture():
            started.set()
            release.wait(3)
            return b"fake image", {"captured_at": "now", "target": "test", "active_window": ""}
        replies = []
        with patch.object(brain.actions, "capture_screen_context", side_effect=capture):
            worker = threading.Thread(target=lambda: replies.append(
                self.agent.handle("what is on my screen", cancel_event=cancelled)))
            worker.start()
            try:
                self.assertTrue(started.wait(2))
                cancelled.set()
            finally:
                release.set()
                worker.join(3)
        self.assertFalse(worker.is_alive())
        self.assertIn("cancelled", replies[0].lower())
        self.agent.llm.vision.assert_not_called()

    def test_stop_during_provider_request_discards_screen_response(self) -> None:
        self.agent.cfg["screen_context_consent"] = True
        self.agent.llm.provider = "gemini"
        started, release, cancelled = threading.Event(), threading.Event(), threading.Event()
        def vision(*_args, **_kwargs):
            started.set()
            release.wait(3)
            return "old answer"
        self.agent.llm.vision = Mock(side_effect=vision)
        replies = []
        captured = (b"fake image", {"captured_at": "now", "target": "test", "active_window": ""})
        with patch.object(brain.actions, "capture_screen_context", return_value=captured):
            worker = threading.Thread(target=lambda: replies.append(
                self.agent.handle("what is on my screen", cancel_event=cancelled)))
            worker.start()
            try:
                self.assertTrue(started.wait(2))
                cancelled.set()
            finally:
                release.set()
                worker.join(3)
        self.assertFalse(worker.is_alive())
        self.assertEqual(replies, ["Screen request cancelled."])

    def test_direct_action_uses_target_validation(self) -> None:
        self.assertIn("could not", self.agent._dispatch_direct_desktop("open_app", {"app": "a\u202eb"}).lower())
        self.action.assert_not_called()
        self.assertEqual(self.agent._dispatch_direct_desktop("open_app", {"app": "Calculator"}), "Opened.")
        self.action.assert_called_once_with("open_app", {"app": "Calculator"})

    def test_clear_notes_requires_one_confirmation_and_expires(self) -> None:
        self.assertIn("Delete all notes", self.agent.handle("clear notes"))
        self.action.assert_not_called()
        self.assertEqual(self.agent.handle("no"), "Okay, cancelled.")
        self.action.assert_not_called()
        with patch.object(brain.time, "monotonic", return_value=100):
            self.agent.handle("clear notes")
        with patch.object(brain.time, "monotonic", return_value=161):
            self.assertIn("expired", self.agent.handle("yes"))
        self.action.assert_not_called()
        self.agent.handle("clear notes")
        self.agent.handle("yes")
        self.action.assert_called_once_with("clear_notes", {}, confirmed=True)

    def test_chat_memory_and_routine_deletion_require_confirmation(self) -> None:
        for command, expected, arguments in (
            ("forget coffee", "forget_memory", {"text": "coffee"}),
            ("forget everything", "clear_memory", {}),
            ("delete routine morning", "delete_routine", {"name": "morning"}),
        ):
            with self.subTest(command=command):
                self.action.reset_mock()
                self.assertIn("confirm", self.agent.handle(command).lower())
                self.action.assert_not_called()
                self.agent.handle("yes")
                self.action.assert_called_once_with(expected, arguments, confirmed=True)

    def test_power_request_does_not_execute_without_confirmation(self) -> None:
        self.assertIn("Restart the computer", self.agent.handle("restart computer"))
        self.action.assert_not_called()
        self.agent.cancel_model_proposal()
        self.assertNotEqual(self.agent.handle("yes"), "Opened.")
        self.action.assert_not_called()

    def test_organizer_never_moves_real_files_even_without_preview_flag(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory)
            source = folder / "example.txt"
            source.write_text("test", encoding="utf-8")
            result = brain.actions.organize_folder(folder, dry_run=False)
            self.assertTrue(result["dry_run"])
            self.assertTrue(source.is_file())
            self.assertEqual(list(folder.iterdir()), [source])

    def test_unsafe_routine_is_rejected_before_any_step(self) -> None:
        self.agent._app = Mock()
        routine = {"steps": [{"action": "open_app", "args": {"app": "Calculator"}},
                             {"action": "type_text", "args": {"text": "hello"}}]}
        with patch.object(brain.routines, "get_routine", return_value=routine), \
             patch.object(brain.routines, "run_routine") as run:
            self.assertIn("No steps were run", self.agent._run_routine("test"))
        run.assert_not_called()
        self.action.assert_not_called()

    def test_typing_and_multi_step_plan_never_execute(self) -> None:
        self.dispatch.stop()
        with patch.object(brain.actions, "type_text") as typing, \
             patch.object(brain.actions, "open_app") as opening:
            self.assertIn("unavailable", self.agent.handle("type hello"))
            self.assertIn("one action", self.agent.handle("open calculator and then open chrome"))
        typing.assert_not_called()
        opening.assert_not_called()

    def test_mentioning_a_url_does_not_open_it(self) -> None:
        self.llm.chat.return_value = "I can explain the address."
        with patch.object(brain.actions, "open_url") as open_url:
            self.assertEqual(self.agent.handle("tell me about https://example.com"),
                             "I can explain the address.")
        open_url.assert_not_called()

    def test_external_link_requires_confirmation_and_preserves_case(self) -> None:
        preview = self.agent.handle("open https://example.com/Path?X=Y")
        self.assertIn("https://example.com/Path?X=Y", preview)
        self.action.assert_not_called()
        self.agent.handle("yes")
        self.action.assert_called_once_with("open_url", {"url": "https://example.com/Path?X=Y"}, confirmed=True)

    def test_search_cancel_and_expiration_prevent_external_action(self) -> None:
        self.assertIn("Google", self.agent.handle("search cats"))
        self.agent.handle("no")
        self.action.assert_not_called()
        with patch.object(brain.time, "monotonic", return_value=100):
            self.agent.handle("search dogs")
        with patch.object(brain.time, "monotonic", return_value=161):
            self.assertIn("expired", self.agent.handle("yes"))
        self.action.assert_not_called()

    def test_external_dispatch_refuses_unconfirmed_or_malformed_targets(self) -> None:
        self.dispatch.stop()
        with patch.object(brain.actions, "open_url") as open_url, \
             patch.object(brain.actions, "web_search") as search:
            self.agent._dispatch("open_url", {"url": "https://example.com"})
            self.agent._dispatch("open_url", {"url": "https://user:pass@example.com"}, confirmed=True)
            self.agent._dispatch("web_search", {"query": "test", "engine": "google"})
        open_url.assert_not_called()
        search.assert_not_called()

    def test_screenshot_requires_approval_and_does_not_run_after_cancel(self) -> None:
        self.dispatch.stop()
        with patch.object(brain.actions, "screenshot", return_value="Saved.") as screenshot:
            self.assertIn("all monitors", self.agent.handle("take a screenshot"))
            screenshot.assert_not_called()
            self.agent.handle("no")
            screenshot.assert_not_called()
            self.agent.handle("take a screenshot")
            self.assertEqual(self.agent.handle("yes"), "Saved.")
            screenshot.assert_called_once()
            self.assertIn("confirm", self.agent._dispatch("screenshot", {}))
            self.agent._dispatch("screenshot", {"extra": True}, confirmed=True)
            screenshot.assert_called_once()

    def test_close_app_requires_approval_and_routine_cannot_bypass_it(self) -> None:
        preview = self.agent.handle("close chrome")
        self.assertIn("unsaved", preview)
        self.action.assert_not_called()
        self.agent.handle("yes")
        self.action.assert_called_once_with("close_app", {"app": "chrome"}, confirmed=True)
        self.action.reset_mock()
        self.assertIn("confirmed", self.agent._execute_routine_step("close_app", {"app": "chrome"}))
        self.action.assert_not_called()

    def test_app_close_does_not_force_termination_or_claim_failed_close(self) -> None:
        with patch.object(brain.actions.subprocess, "run", return_value=Mock(returncode=1)) as run, \
             patch.object(brain.actions, "_audit") as log:
            result = brain.actions.close_app("chrome")
        self.assertNotIn("/F", run.call_args.args[0])
        self.assertIn("could not", result.lower())
        log.assert_not_called()

    def test_switch_window_rejects_ambiguous_targets(self) -> None:
        windows = [brain.actions._WindowInfo(1, "Document A - Editor"),
                   brain.actions._WindowInfo(2, "Document B - Editor")]
        with patch.object(brain.actions, "list_windows", return_value=windows):
            result = brain.actions.switch_window("Editor")
        self.assertIn("More than one", result)

    def test_partial_file_name_does_not_open_an_unreviewed_target(self) -> None:
        with patch.object(brain.actions, "open_file") as open_file:
            reply = self.agent.handle("open report file")
        self.assertIn("exact target", reply)
        open_file.assert_not_called()

    def test_switch_window_does_not_claim_success_when_windows_refuses(self) -> None:
        windows = [brain.actions._WindowInfo(1, "Document - Editor")]
        user32 = Mock()
        user32.SetForegroundWindow.return_value = 0
        with patch.object(brain.actions, "list_windows", return_value=windows), \
             patch.object(brain.actions.ctypes, "windll", types.SimpleNamespace(user32=user32)), \
             patch.object(brain.actions, "_audit") as audit:
            result = brain.actions.switch_window("Editor")
        self.assertIn("did not allow", result)
        audit.assert_not_called()

    def test_confirmed_external_action_runs_once_with_reviewed_target(self) -> None:
        self.dispatch.stop()
        with patch.object(brain.actions, "open_url", return_value="Opened.") as open_url:
            self.assertIn("example.com/Path", self.agent.handle("open https://example.com/Path"))
            open_url.assert_not_called()
            self.assertEqual(self.agent.handle("yes"), "Opened.")
            open_url.assert_called_once_with("https://example.com/Path")

    def test_write_plugin_command_is_blocked_before_handler(self) -> None:
        handler = Mock(return_value="sent")
        plugin = types.SimpleNamespace(enabled=True, reviewed=True, instance=object(),
            manifest=types.SimpleNamespace(name="email_calendar"),
            _api=types.SimpleNamespace(get_commands=lambda: {
                "send_email": {"patterns": ["send email"], "handler": handler}}))
        self.agent._app = types.SimpleNamespace(plugins=types.SimpleNamespace(plugins={"email": plugin}))
        reply = brain.Brain._dispatch_plugin_command(self.agent, "send email")
        self.assertIn("unavailable", reply)
        handler.assert_not_called()

    def test_bulk_clear_endpoints_refuse_to_bypass_confirmation(self) -> None:
        import server
        for path in ("/api/notes/clear", "/api/reminders/clear"):
            with self.subTest(path=path):
                handler = server.Handler.__new__(server.Handler)
                handler.app = Mock()
                handler.path = path
                handler._trusted_local_request = Mock(return_value=True)
                handler._authorized_api = Mock(return_value=True)
                handler._body = Mock(return_value={})
                handler._json = Mock()
                with patch.object(brain.actions, "clear_notes") as clear:
                    handler.do_POST()
                clear.assert_not_called()
                handler.app.reminders.clear.assert_not_called()
                self.assertEqual(handler._json.call_args.args[1], 403)

    def test_routine_endpoint_refuses_unsafe_steps_before_starting_thread(self) -> None:
        import server
        handler = server.Handler.__new__(server.Handler)
        handler.app = Mock()
        handler.path = "/api/routines/run"
        handler._trusted_local_request = Mock(return_value=True)
        handler._authorized_api = Mock(return_value=True)
        handler._body = Mock(return_value={"name": "unsafe"})
        handler._json = Mock()
        with patch.object(server.routines, "get_routine", return_value={"steps": [
                {"action": "type_text", "args": {"text": "hello"}}]}), \
             patch.object(server.threading, "Thread") as thread:
            handler.do_POST()
        thread.assert_not_called()
        self.assertEqual(handler._json.call_args.args[1], 403)

    def test_window_review_is_bounded_and_read_only(self) -> None:
        import server
        import desktop_inspection
        handler = server.Handler.__new__(server.Handler)
        handler.app = Mock()
        windows = [brain.actions._WindowInfo(i, f"Window {i}") for i in range(60)]
        handler.app.window_selections = desktop_inspection.WindowSelections(lambda: windows, lambda _: 123)
        handler.path = "/api/windows/review"
        handler._trusted_local_request = Mock(return_value=True)
        handler._authorized_api = Mock(return_value=True)
        handler._body = Mock(return_value={})
        handler._json = Mock()
        with patch.object(brain.actions, "switch_window") as switch:
            handler.do_POST()
        payload = handler._json.call_args.args[0]
        self.assertEqual(len(payload["windows"]), 50)
        self.assertTrue(payload["limited"])
        self.assertEqual(set(payload), {"windows", "limited"})
        switch.assert_not_called()

    def test_window_inspection_discards_results_after_selection_is_cleared(self) -> None:
        import server
        import desktop_inspection
        handler = server.Handler.__new__(server.Handler)
        handler.app = Mock()
        windows = [brain.actions._WindowInfo(10, "Example")]
        handler.app.window_selections = desktop_inspection.WindowSelections(lambda: windows, lambda _: 123)
        token = handler.app.window_selections.refresh()[0][0]["token"]
        handler.path = "/api/windows/inspect"
        handler._trusted_local_request = Mock(return_value=True)
        handler._authorized_api = Mock(return_value=True)
        handler._body = Mock(return_value={"token": token})
        handler._json = Mock()
        def inspect(_hwnd):
            handler.app.window_selections.clear()
            return [{"name": "Private", "type": "button"}]
        with patch.object(desktop_inspection, "inspect_window", side_effect=inspect):
            handler.do_POST()
        self.assertEqual(handler._json.call_args.args[1], 400)
        self.assertNotIn("Private", str(handler._json.call_args))

    def test_desktop_action_requires_visible_stop_control(self) -> None:
        import server
        handler = server.Handler.__new__(server.Handler)
        handler.app = Mock()
        handler.app.desktop_actions.status.return_value = {"state": "idle"}
        handler.app.desktop_tasks.status.return_value = {"state": "idle", "task_id": None}
        handler.path = "/api/desktop-actions/confirm"
        handler._trusted_local_request = Mock(return_value=True)
        handler._authorized_api = Mock(return_value=True)
        handler._body = Mock(return_value={"token": "fixture-token"})
        handler._json = Mock()
        with patch.dict(server.os.environ, {"HELPIE_CONTROL_TOKEN": "fixture"}), \
             patch.object(server.desktop_shell, "request", return_value=False):
            handler.do_POST()
        handler.app.desktop_actions.confirm.assert_not_called()
        self.assertEqual(handler._json.call_args.args[1], 503)

    def test_desktop_indicator_requires_ready_and_never_hides_new_action(self) -> None:
        import server
        app = Mock()
        app.desktop_actions.status.return_value = {"state": "complete"}
        app.desktop_tasks.status.return_value = {"state": "idle", "task_id": None}
        app.desktop_indicator_ready.wait.return_value = False
        with patch.dict(server.os.environ, {"HELPIE_CONTROL_TOKEN": "fixture"}), \
             patch.object(server.desktop_shell, "request", return_value=True) as request:
            with self.assertRaises(RuntimeError):
                server._confirm_desktop_action(app, "token")
            app.desktop_actions.confirm.assert_not_called()
            self.assertEqual([call.args[0] for call in request.call_args_list],
                             ["desktop-action", "hide-desktop-action"])
            request.reset_mock()
            app.desktop_actions.status.side_effect = [{"state": "complete"}, {"state": "armed"}]
            server._hide_desktop_indicator_when_finished(app)
            request.assert_not_called()

    def test_desktop_action_requires_shell(self) -> None:
        import server
        app = Mock()
        with patch.dict(server.os.environ, {"HELPIE_CONTROL_TOKEN": ""}):
            with self.assertRaises(RuntimeError):
                server._confirm_desktop_action(app, "token")
        app.desktop_actions.confirm.assert_not_called()

    def test_desktop_review_prepare_and_cancel_use_dedicated_routes(self) -> None:
        import server
        handler = server.Handler.__new__(server.Handler)
        handler.app = Mock()
        handler._trusted_local_request = Mock(return_value=True)
        handler._authorized_api = Mock(return_value=True)
        handler._body = Mock(return_value={"token": "fixture", "text": "şöyle"})
        handler._json = Mock()
        handler.path = "/api/desktop-actions/review"
        handler.app.desktop_actions.review.return_value = [{"token": "control", "type": "insert", "name": "Field"}]
        handler.do_POST()
        handler.app.desktop_actions.review.assert_called_once_with("fixture")
        handler.path = "/api/desktop-actions/prepare"
        handler.app.desktop_actions.prepare.return_value = ("draft", "Preview")
        handler.do_POST()
        handler.app.desktop_actions.prepare.assert_called_once_with("fixture", "şöyle")
        handler.path = "/api/desktop-actions/cancel"
        handler.do_POST()
        handler.app.desktop_actions.cancel.assert_called_once_with()
        handler.app.desktop_actions.confirm.assert_not_called()

    def test_user_commands_route_through_direct_policy(self) -> None:
        with patch.object(brain.action_policy, "review_direct_action", wraps=brain.action_policy.review_direct_action) as review:
            self.assertEqual(self.agent.handle("open calculator"), "Opened.")
            review.assert_called_once()
            self.assertEqual(review.call_args.args[0], "open_app")
        self.action.assert_called_once()

    def test_find_duplicates_is_always_a_preview(self) -> None:
        result = {"folder": "Downloads", "groups": 1, "removed": 1,
                  "freed_bytes": 10, "details": ["Duplicate: example.txt"]}
        with patch.object(self.agent, "_resolve_folder", return_value=Path("Downloads")), \
             patch.object(brain.actions, "remove_duplicates", return_value=result) as find:
            reply = self.agent.handle("find duplicates in downloads")
        find.assert_called_once_with(Path("Downloads"), True)
        self.assertIn("No files were deleted", reply)

    def test_file_removal_is_not_sent_to_model_or_reported_as_done(self) -> None:
        for command in ("delete this file", "remove these files", "dosyayı sil", "klasörü kaldır"):
            with self.subTest(command=command):
                reply = self.agent.handle(command)
                self.assertIn("not available yet", reply)
                self.assertIn("haven't moved or deleted", reply)
        self.llm.chat.assert_not_called()
        self.action.assert_not_called()

    def test_deleted_files_list_is_honest_while_recycle_is_unavailable(self) -> None:
        for command in ("show files you deleted", "show deleted files", "sildiğin dosyaları listele"):
            with self.subTest(command=command):
                self.assertIn("no completed", self.agent.handle(command).lower())
        self.llm.chat.assert_not_called()

    def test_deleted_files_list_uses_only_session_receipts(self) -> None:
        app = Mock()
        app.recycle_broker.available.return_value = True
        app.recycle_broker.recent.return_value = ["example.txt", "folder/report.pdf"]
        self.agent._app = app
        reply = self.agent.handle("show files you deleted")
        self.assertIn("example.txt", reply)
        self.assertIn("folder/report.pdf", reply)
        self.llm.chat.assert_not_called()

    def test_recycle_history_exposes_invisible_direction_controls(self) -> None:
        app = Mock()
        app.recycle_broker.available.return_value = True
        app.recycle_broker.recent.return_value = ["report\u202eexe.pdf"]
        self.agent._app = app
        self.assertIn("report\\u202eexe.pdf", self.agent.handle("show files you deleted"))

    def test_recycle_bin_requires_confirmation_and_executes_once(self) -> None:
        self.dispatch.stop()
        with patch.object(brain.actions, "empty_recycle_bin", return_value="Done") as empty:
            self.assertIn("Permanently", self.agent.handle("empty recycle bin"))
            empty.assert_not_called()
            self.assertEqual(self.agent.handle("yes"), "Done")
            empty.assert_called_once_with()
            self.agent.handle("empty recycle bin")
            self.assertIn("cancelled", self.agent.handle("no").lower())
            empty.assert_called_once()

    def test_recycle_bin_cannot_run_in_plan_or_routine_without_confirmation(self) -> None:
        self.dispatch.stop()
        with patch.object(brain.actions, "empty_recycle_bin") as empty:
            self.agent._in_plan = True
            self.assertIn("separately", self.agent.handle("empty recycle bin"))
            self.agent._in_plan = False
            self.assertIn("confirm", self.agent._execute_routine_step("empty_recycle_bin", {}))
            empty.assert_not_called()

    def test_recycle_bin_proposal_expires_and_stop_cancels(self) -> None:
        self.dispatch.stop()
        with patch.object(brain.actions, "empty_recycle_bin") as empty:
            with patch.object(brain.time, "monotonic", return_value=100):
                self.agent.handle("empty recycle bin")
            with patch.object(brain.time, "monotonic", return_value=161):
                self.assertIn("expired", self.agent.handle("yes").lower())
            self.agent.handle("empty recycle bin")
            self.agent.cancel_model_proposal()
            self.assertIsNone(self.agent._model_proposal)
            empty.assert_not_called()

    def test_recycle_bin_reports_failure_when_windows_command_fails(self) -> None:
        result = Mock(returncode=1)
        with patch.object(brain.actions.subprocess, "run", return_value=result), \
             patch.object(brain.actions.audit, "log") as log:
            self.assertIn("could not", brain.actions.empty_recycle_bin().lower())
            log.assert_called_once_with("Emptied the recycle bin", ok=False)

    def test_recycle_bin_reports_success_only_after_successful_command(self) -> None:
        result = Mock(returncode=0)
        with patch.object(brain.actions.subprocess, "run", return_value=result), \
             patch.object(brain.actions, "_audit") as log:
            self.assertEqual(brain.actions.empty_recycle_bin(), "Recycle Bin emptied.")
            log.assert_called_once_with("Emptied the recycle bin")


if __name__ == "__main__":
    unittest.main()
