from __future__ import annotations

import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "core"))
from server import TurnMetrics


class LatencyMetricsTests(unittest.TestCase):
    def setUp(self):
        local = Path(__file__).resolve().parents[1] / ".codex-local" / "qa"
        local.mkdir(parents=True, exist_ok=True)
        self.temp = tempfile.TemporaryDirectory(dir=local)
        self.addCleanup(self.temp.cleanup)
        self.metrics = TurnMetrics()

    def test_latency_metrics(self):
        self.metrics.mark(1, "start", 100)
        self.metrics.mark(1, "text", 3100)
        self.assertEqual(self.metrics.summary()["first_ms"], 3000)
        self.metrics.mark(1, "text", 4000)
        self.assertEqual(self.metrics.summary()["first_ms"], 3000)

    def test_missing_text_or_end(self):
        self.metrics.mark(1, "start", 100)
        self.assertIsNone(self.metrics.summary()["first_ms"])
        self.assertIsNone(self.metrics.summary()["total_ms"])
        self.metrics.mark(1, "text", 3100)
        self.assertIsNone(self.metrics.summary()["total_ms"])
        self.metrics.mark(1, "done", 4100)
        self.assertEqual(self.metrics.summary()["total_ms"], 4000)

    def test_audio_and_bounded_turns(self):
        for turn in range(101):
            self.metrics.mark(turn, "start", 100)
            self.metrics.mark(turn, "audio", 125)
        self.assertEqual(self.metrics.summary()["audio_ms"], 25)
        self.assertEqual(self.metrics.summary()["turns"], 100)

    def test_real_reply_publishes_and_queues_metrics(self):
        import test_lesson_session
        fixture = test_lesson_session.LessonIntegration()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        app = fixture.app
        app.metrics = self.metrics
        app._turns_lock = threading.Lock()
        app._active_turns = set()
        app.scribble = Mock()
        app._no_voice = False
        app.speaker.say.return_value = True
        self.assertEqual(app.reply("Hello there"), "Ordinary answer.")
        summary = self.metrics.summary()
        self.assertIsNotNone(summary["first_ms"])
        self.assertIsNotNone(summary["audio_ms"])
        self.assertIsNotNone(summary["total_ms"])
        app.speaker.say.assert_called_once_with("Ordinary answer.")

    def test_rejected_audio_is_not_marked(self):
        import test_lesson_session
        fixture = test_lesson_session.LessonIntegration()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        app = fixture.app
        app.metrics = self.metrics
        app._turns_lock = threading.Lock()
        app._active_turns = set()
        app.scribble = Mock()
        app._no_voice = False
        app.speaker.say.return_value = False
        app.reply("Hello there")
        self.assertIsNone(self.metrics.summary()["audio_ms"])

    def test_speaker_reports_actual_enqueue_result_without_audio(self):
        from voice import Speaker
        speaker = Speaker.__new__(Speaker)
        speaker._enqueue = Mock(return_value=False)
        with patch.dict("os.environ", {"HELPIE_NO_VOICE": "0"}):
            self.assertFalse(speaker.say("Synthetic text"))
            speaker._enqueue.return_value = True
            self.assertTrue(speaker.say("Synthetic text"))
            self.assertFalse(speaker.say(" "))
        with patch.dict("os.environ", {"HELPIE_NO_VOICE": "1"}):
            self.assertFalse(speaker.say("Synthetic text"))
