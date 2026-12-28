from __future__ import annotations

import sys
import threading
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "core"))
from lesson_session import LessonSession, transition
import server


class Contract(unittest.TestCase):
    def test_lesson_session(self):
        self.assertEqual(transition((2, 4, 'play'), 'back', 4), (1, 5, 'pause'))
        self.assertEqual(transition((1, 5, 'pause'), 'next', 4), (1, 5, 'pause'))
        self.assertEqual(transition((0, 5, 'pause'), 'back', 5)[0], 0)
        self.assertEqual(transition((1, 6, 'stop'), 'play', 6), (1, 6, 'stop'))

    def test_lesson_session_1(self):
        self.assertEqual(transition((1, 5, 'pause'), 'advance', 4), (1, 5, 'pause'))

    def test_lesson_session_2(self):
        self.assertEqual(transition((0, 5, 'pause'), 'back', 5)[0], 0)

    def test_lesson_session_3(self):
        stopped = transition((1, 5, 'play'), 'stop', 5)
        self.assertEqual(transition(stopped, 'advance', stopped[1]), stopped)

    def test_late_finish_double_press_and_close(self):
        player = Mock(return_value=True)
        halt = Mock()
        session = LessonSession(3, player, halt)
        session.command('play', 0)
        old_epoch = session.snapshot()['epoch']
        session.command('next', old_epoch)
        self.assertFalse(session.finished(0, old_epoch, True))
        with self.assertRaises(ValueError):
            session.command('next', old_epoch)
        epoch = session.snapshot()['epoch']
        session.command('back', epoch)
        self.assertEqual(session.snapshot()['index'], 0)
        session.close()
        self.assertFalse(session.finished(0, epoch, True))
        self.assertEqual(session.snapshot()['mode'], 'stop')

    def test_playback_finishes_only_current_segment(self):
        player = Mock(return_value=True)
        session = LessonSession(2, player, Mock())
        session.command('play', 0)
        epoch = session.snapshot()['epoch']
        self.assertTrue(session.finished(0, epoch, True))
        self.assertFalse(session.finished(0, epoch, True))
        self.assertTrue(session.finished(1, session.snapshot()['epoch'], True))
        self.assertEqual(session.snapshot()['mode'], 'done')

    def test_silent_player_keeps_manual_controls(self):
        session = LessonSession(2, Mock(return_value=False), Mock())
        session.command('play', 0)
        self.assertEqual(session.snapshot()['mode'], 'pause')
        epoch = session.snapshot()['epoch']
        session.command('next', epoch)
        self.assertEqual(session.snapshot()['index'], 1)


class LessonIntegration(unittest.TestCase):
    def setUp(self):
        self.app = server.App.__new__(server.App)
        self.app._visual_turn = threading.local()
        self.app._visual_annotations_lock = threading.RLock()
        self.app._visual_annotations = {}
        self.app._paper_lock = threading.RLock()
        self.app._paper_answers = {}
        self.app._voice_turn_guard = threading.RLock()
        self.app.bus, self.app.history, self.app.brain = Mock(), Mock(), Mock()
        self.app.history.current = "test-thread"
        self.app.history.current_chat.return_value = {"id": "test-thread"}
        self.app.history.lesson_rows.return_value = []
        self.app.brain.handle.return_value = "Ordinary answer."
        self.app.speaker = Mock()
        self.app.speaker.say_segments.return_value = True
        self.app.push_state = Mock()
        self.patches = [
            patch.object(server.desktop_shell, "request", return_value=True),
            patch.object(server.audit, "log"),
        ]
        for item in self.patches:
            item.start()
            self.addCleanup(item.stop)

    def test_real_turn_card_controls_and_turkish_followup(self):
        self.app._reply_turn("Solve 2x+3=11", "chat", threading.Event())
        session = self.app._active_lesson
        card_id = session.card_id
        self.assertTrue(server.visual_notes.get_card(card_id))
        first = session.snapshot()
        old_finish = self.app.speaker.say_segments.call_args.args[2]
        state = self.app.lesson_control(card_id, "back", first["epoch"])
        self.assertEqual(state["index"], 0)
        self.assertEqual(state["mode"], "pause")
        old_finish(0, True)
        self.assertEqual(session.snapshot(), state)
        state = self.app.lesson_control(card_id, "next", state["epoch"])
        answer = self.app._reply_turn("Bu adımı açıkla", "chat", threading.Event())
        self.assertIn("Step 2:", answer)
        self.assertEqual(session.snapshot()["index"], 1)
        self.app._reply_turn("Hello there", "chat", threading.Event())
        self.assertIsNone(self.app.card_lesson_progress(card_id))
        self.assertEqual(session.snapshot()["mode"], "stop")
        server.visual_notes.discard_card(card_id)

    def test_endpoint_validates_and_rejects_stale_control(self):
        self.app._reply_turn("Solve 2x+3=11", "chat", threading.Event())
        session = self.app._active_lesson
        card_id = session.card_id
        epoch = session.snapshot()["epoch"]
        handler = server.Handler.__new__(server.Handler)
        handler.path = "/api/lesson/control"
        handler.app = self.app
        handler._trusted_local_request = Mock(return_value=True)
        handler._authorized_api = Mock(return_value=True)
        handler._json = Mock()
        handler._body = Mock(return_value={"card_id": card_id, "epoch": epoch, "command": "pause"})
        handler.do_POST()
        self.assertEqual(handler._json.call_args.args[0]["lesson"]["mode"], "pause")
        handler.do_POST()
        self.assertEqual(handler._json.call_args.args[1], 409)
        handler._body.return_value["extra"] = True
        handler.do_POST()
        self.assertEqual(handler._json.call_args.args[1], 400)
        self.app.discard_paper_card(card_id)

    def test_partial_app_without_speaker_retains_manual_controls(self):
        del self.app.speaker
        lesson = {"steps": [{"equation": "x = 1", "why": "Simplify."}],
                  "expression": "x + 1 = 2", "answer": "x = 1", "check": "1 + 1 = 2"}
        plan = server.speech_sync.SpeechPresentation(
            [("First.", [], 1), ("Answer.", [], 1), ("Check.", [], 1)],
            [{"kind": "math_lesson", **lesson}])
        plan.lesson_session = self.app._make_lesson_session(plan, lesson)
        self.app._schedule_explanation("First.", [], None, plan)
        state = plan.lesson_session.snapshot()
        self.assertEqual(state["mode"], "pause")
        self.assertEqual(plan.lesson_session.command("next", state["epoch"])["index"], 1)

    def test_stop_detaches_active_lesson_and_does_not_capture_followup(self):
        self.app._reply_turn("Solve 2x+3=11", "chat", threading.Event())
        session = self.app._active_lesson
        state = self.app.lesson_control(session.card_id, "stop", session.snapshot()["epoch"])
        self.assertEqual(state["mode"], "stop")
        self.assertIsNone(self.app._active_lesson)
        with self.assertRaises(KeyError):
            self.app.lesson_control(session.card_id, "play", state["epoch"])
        self.assertIsNone(self.app._lesson_followup("Bu adımı açıkla"))
        server.visual_notes.discard_card(session.card_id)

    def test_old_card_cannot_stop_new_lesson(self):
        self.app._reply_turn("Solve 2x+3=11", "chat", threading.Event())
        old = self.app._active_lesson
        self.app._reply_turn("Solve 3x+1=10", "chat", threading.Event())
        current = self.app._active_lesson
        with self.assertRaises(KeyError):
            self.app.lesson_control(old.card_id, "stop", old.snapshot()["epoch"])
        self.assertIs(self.app._active_lesson, current)
        server.visual_notes.discard_card(old.card_id)
        server.visual_notes.discard_card(current.card_id)


if __name__ == '__main__':
    unittest.main()
