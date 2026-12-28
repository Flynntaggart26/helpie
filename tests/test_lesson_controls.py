from __future__ import annotations

import threading
import unittest
from unittest.mock import Mock

import test_lesson_session as fixture

server = fixture.server


class LessonControlsIntegration(unittest.TestCase):
    def setUp(self):
        fixture.LessonIntegration.setUp(self)

    def test_explain_returns_verified_current_step(self):
        self.app._reply_turn("Solve 2x+3=11", "chat", threading.Event())
        session = self.app._active_lesson
        handler = server.Handler.__new__(server.Handler)
        handler.path = "/api/lesson/control"
        handler.app = self.app
        handler._trusted_local_request = Mock(return_value=True)
        handler._authorized_api = Mock(return_value=True)
        handler._json = Mock()
        handler._body = Mock(return_value={"card_id": session.card_id,
                                          "epoch": session.snapshot()["epoch"],
                                          "command": "explain"})
        handler.do_POST()
        lesson = handler._json.call_args.args[0]["lesson"]
        self.assertEqual(lesson["mode"], "pause")
        self.assertIn(session.lesson["steps"][0]["equation"], lesson["explanation"])
        self.assertIn(session.lesson["steps"][0]["why"], lesson["explanation"])
        self.assertIn("Step 1:", self.app._reply_turn("Burayı anlamadım", "chat", threading.Event()))
        server.visual_notes.discard_card(session.card_id)

    def test_text_controls_preserve_unrelated_messages(self):
        self.app._reply_turn("Solve 2x+3=11", "chat", threading.Event())
        session = self.app._active_lesson
        self.assertEqual(self.app._reply_turn("duraklat", "chat", threading.Event()), "Lesson paused.")
        self.assertEqual(session.snapshot()["mode"], "pause")
        self.assertEqual(self.app._reply_turn("devam et", "chat", threading.Event()), "Lesson resumed.")
        self.assertEqual(session.snapshot()["mode"], "play")
        self.assertIsNone(self.app._lesson_text_control("pause music"))
        self.assertEqual(self.app._reply_turn("Hello there", "chat", threading.Event()), "Ordinary answer.")
        server.visual_notes.discard_card(session.card_id)

    def test_followup_audits_once_without_content(self):
        self.app._reply_turn("Solve 2x+3=11", "chat", threading.Event())
        session = self.app._active_lesson
        server.audit.log.reset_mock()
        answer = self.app._reply_turn("Burayı anlamadım", "chat", threading.Event())
        self.assertIn("Step 1:", answer)
        server.audit.log.assert_called_once_with("Explained a lesson step", source="notes")
        server.audit.log.reset_mock()
        self.assertIsNone(self.app._lesson_followup("What is the weather?"))
        server.audit.log.assert_not_called()
        server.visual_notes.discard_card(session.card_id)
