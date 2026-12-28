from __future__ import annotations

import sys
import threading
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "core"))
from suggestion_policy import eligible


class Contract(unittest.TestCase):
    def test_suggestion_policy(self):
        self.assertFalse(eligible(False, 900, 0, False))
        self.assertFalse(eligible(True, 299, 0, False))
        self.assertFalse(eligible(True, 300, 3, False))
        self.assertFalse(eligible(True, 300, 0, True))
        self.assertTrue(eligible(True, 300, 0, False))

    def test_suggestion_policy_1(self):
        import config
        self.assertIs(config.DEFAULTS.get("suggest_next", False), False)
        self.assertFalse(eligible(False, 300, 0, False))

    def test_suggestion_policy_2(self):
        self.assertFalse(eligible(True, 0, 0, False))
        self.assertFalse(eligible(True, 300, 3, False))

    def test_suggestion_policy_3(self):
        self.assertFalse(eligible(True, 300, 0, True))

    def test_session_limits_and_duplicate_turn(self):
        from suggestion_policy import SuggestionWindow
        window = SuggestionWindow()
        first = window.begin()
        with patch("suggestion_policy.time.monotonic", side_effect=[10, 10, 309, 310, 610, 910]):
            self.assertTrue(window.reserve(True, first, False))
            self.assertFalse(window.reserve(True, first, False))
            second = window.begin()
            self.assertFalse(window.reserve(True, second, False))
            self.assertTrue(window.reserve(True, second, False))
            self.assertTrue(window.reserve(True, window.begin(), False))
            self.assertFalse(window.reserve(True, window.begin(), False))


class SuggestionIntegration(unittest.TestCase):
    def setUp(self):
        import test_lesson_session as fixture
        fixture.LessonIntegration.setUp(self)
        self.app.cfg = {"suggest_next": True}
        self.app.brain.pending = None
        self.app.brain._model_proposal = None
        self.app.brain._focus_pending = None
        self.app._speech_turn_id = 0
        self.app._speech_schedule_lock = threading.RLock()
        self.app._suggestions = __import__("suggestion_policy").SuggestionWindow()
        self.app._schedule_explanation = Mock()

    def events(self):
        return [call.args[0] for call in self.app.bus.push.call_args_list
                if call.args[0].get("type") == "suggestion"]

    def test_completed_lesson_only_and_throttle(self):
        self.app._reply_turn("Solve 2x+3=11", "chat", threading.Event())
        events = self.events()
        self.assertEqual(len(events), 1)
        self.assertEqual(events[0]["kind"], "lesson")
        self.assertEqual(events[0]["thread"], "test-thread")
        self.assertTrue(events[0]["response_id"])
        self.app.brain.handle.assert_not_called()
        self.app._reply_turn("Solve 3x+1=7", "chat", threading.Event())
        self.assertEqual(len(self.events()), 1)

    def test_pending_and_disabled_suppress(self):
        self.app.brain.pending = ("approval", {})
        self.app._reply_turn("Solve 2x+3=11", "chat", threading.Event())
        self.assertFalse(self.events())
        self.app.brain.pending = None
        self.app.cfg["suggest_next"] = False
        self.app._reply_turn("Solve 2x+3=11", "chat", threading.Event())
        self.assertFalse(self.events())

    def test_cancelled_and_stale_turn_suppress(self):
        cancel = threading.Event()
        cancel.set()
        self.app._reply_turn("Solve 2x+3=11", "chat", cancel)
        self.assertFalse(self.events())
        self.app._speech_turn_id = 5
        turn = self.app._suggestions.begin()
        self.app._suggestion_completed("test-thread", turn, "response", "lesson", threading.Event(), 4)
        self.assertFalse(self.events())
        self.app.history.current = "other-thread"
        self.app._suggestion_completed("test-thread", turn, "response", "lesson", threading.Event(), 5)
        self.assertFalse(self.events())

    def test_file_review_and_desktop_approvals_suppress(self):
        import file_review
        import desktop_inspection
        self.app.file_review_drafts = file_review.ReviewDrafts()
        self.app.desktop_actions = desktop_inspection.DesktopActions(Mock(), Mock())
        with patch.object(self.app.file_review_drafts, "_verify"):
            self.app.file_review_drafts.prepare(Path("synthetic"), "files", [])
        self.app._reply_turn("Solve 2x+3=11", "chat", threading.Event())
        self.assertFalse(self.events())
        self.app.file_review_drafts.cancel()
        with self.app.desktop_actions._lock:
            self.app.desktop_actions._drafts["synthetic"] = (None, None, float("inf"))
        self.app._reply_turn("Solve 2x+3=11", "chat", threading.Event())
        self.assertFalse(self.events())
        self.app.desktop_actions.cancel()

    def test_early_control_invalidates_delayed_suggestion(self):
        old_turn = self.app._suggestions.begin()
        self.app._lesson_followup = Mock(return_value="Step 1: explanation.")
        self.app._reply_turn("Explain this step", "chat", threading.Event())
        self.app._suggestion_completed("test-thread", old_turn, "old-response", "lesson", threading.Event())
        self.assertFalse(self.events())

    def test_review_reuses_only_current_thread_card_and_falls_back(self):
        import server
        self.app._reply_turn("Solve 2x+3=11", "chat", threading.Event())
        response_id = self.events()[0]["response_id"]
        card_id = self.app._response_cards[response_id]
        self.addCleanup(server.visual_notes.discard_card, card_id)
        server.desktop_shell.request.reset_mock()
        self.assertTrue(self.app.open_response_card(response_id))
        server.desktop_shell.request.assert_called_once_with("card-open-" + card_id)
        self.app.history.current = "other-thread"
        self.assertIsNone(self.app.open_response_card(response_id))
        self.assertEqual(server.desktop_shell.request.call_count, 1)
        self.app.history.current = "test-thread"
        server.visual_notes.discard_card(card_id)
        self.assertTrue(self.app.open_response_card(response_id))
        replacement = self.app._response_cards[response_id]
        self.addCleanup(server.visual_notes.discard_card, replacement)
        self.assertNotEqual(replacement, card_id)

    def test_suggestion_setting_audits_only_changes(self):
        import server
        self.app._live_capture_status = {"active": False}
        self.app._ensure_speech_sync = Mock()
        self.app.public_cfg = Mock(return_value={})
        self.app.speaker.cloud_consent = False
        with (patch.object(server.config, "save"),
              patch.object(server.actions, "set_background_mode"),
              patch.object(server.actions, "set_screen_context_consent"),
              patch.object(server.actions, "set_screen_capture_target")):
            server.audit.log.reset_mock()
            self.app.update_settings({"suggest_next": False})
            server.audit.log.assert_called_once_with("Changed next-step suggestion setting", source="settings")
            server.audit.log.reset_mock()
            self.app.update_settings({"suggest_next": False})
            server.audit.log.assert_not_called()
