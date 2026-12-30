from __future__ import annotations

from pathlib import Path
import sys
import tempfile
import threading
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "core"))
import brain
import scribble
import server


class ScreenScopeTests(unittest.TestCase):
    def test_embedded_explicit_screen_request(self):
        self.assertTrue(brain.current_screen_request(
            "I'm talking about this one on my screen now look at my screen and answer the question please"))
        self.assertFalse(brain.current_screen_request("Don't look at my screen"))

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(dir=Path(__file__).parent)
        self.addCleanup(self.temp.cleanup)
        audit_log = patch.object(brain.audit, "log")
        audit_log.start()
        self.addCleanup(audit_log.stop)

    def test_screen_scope(self):
        self.assertEqual(scribble.capture_scope(False, None, True), "none")
        self.assertEqual(scribble.capture_scope(False, (1, 2, 20, 20), False), "none")
        self.assertEqual(scribble.capture_scope(False, (1, 2, 20, 20), True), "region")
        self.assertEqual(scribble.capture_scope(True, None, True), "full")
        self.assertEqual(scribble.capture_scope(True, None, False), "none")

    def test_invalid_region_cannot_authorize_capture(self):
        for region in ((1, 2, 1, 20), (1, 2, 20, float("nan")), (), (True, 2, 20, 20)):
            with self.subTest(region=region):
                self.assertEqual(scribble.capture_scope(False, region, True), "none")

    def test_model_action_cannot_capture_for_ordinary_chat(self):
        model = Mock(available=True, provider="ollama")
        with patch.object(brain, "LlmBrain", return_value=model), patch.object(brain.memory, "as_prompt", return_value=""):
            agent = brain.Brain({"screen_context_consent": True})
        with patch.object(brain.actions, "capture_screen_context") as capture, \
             patch.object(brain.actions, "weather") as weather:
            agent.handle("Hello", source="chat")
            agent._dispatch("read_screen", {"prompt": "What is on my screen?"})
            capture.assert_not_called()
            weather.assert_not_called()

    def test_ordinary_companion_turn_does_not_claim_selection(self):
        app = server.App.__new__(server.App)
        app._turns_lock = threading.Lock()
        app._active_turns = set()
        app.scribble = Mock()
        app.scribble.has_selection.return_value = False
        app._reply_turn = Mock(return_value="Hello")
        self.assertEqual(app.reply("Hello", source="companion"), "Hello")
        app.scribble.claim.assert_not_called()

    def test_drawn_selection_supplies_context_without_magic_words(self):
        app = server.App.__new__(server.App)
        app._turns_lock = threading.Lock()
        app._active_turns = set()
        app.scribble = Mock()
        app.scribble.has_selection.return_value = True
        selection = {"status": "selected"}
        app.scribble.claim.return_value = selection
        app._reply_turn = Mock(return_value="Answer")
        self.assertEqual(app.reply("Why is the answer 42?", source="companion"), "Answer")
        self.assertIs(app._reply_turn.call_args.args[3], selection)
        app.scribble.finish.assert_called_once_with(selection)
