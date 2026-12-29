from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch
import threading

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "core"))
from voice import SentenceQueue
import server


class VoiceSentenceTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory(dir=ROOT / ".codex-local")
        self.addCleanup(self.directory.cleanup)
        self.environment = patch.dict(os.environ, {
            "HELPIE_NO_VOICE": "1", "HELPIE_DATA_DIR": self.directory.name,
            "TEMP": self.directory.name, "TMP": self.directory.name,
        })
        self.environment.start()
        self.addCleanup(self.environment.stop)

    def test_voice_sentence(self):
        queue = SentenceQueue()
        self.assertEqual(queue.feed(1, "3.14", False), [])
        self.assertEqual(queue.feed(1, " tamam. ", False), ["3.14 tamam."])
        queue.cancel(1)
        self.assertEqual(queue.feed(1, " Later.", True), [])

    def test_fragments_final_and_turn_isolation(self):
        queue = SentenceQueue()
        self.assertEqual(queue.feed(2, "Hello", False), [])
        self.assertEqual(queue.feed(2, "! Next", False), ["Hello!"])
        self.assertEqual(queue.feed(2, " sentence", True), ["Next sentence"])
        self.assertEqual(queue.feed(2, "duplicate", True), [])
        self.assertEqual(queue.feed(3, "New turn.", True), ["New turn."])

    def test_decimal_across_chunks_and_multiple_sentences(self):
        queue = SentenceQueue()
        self.assertEqual(queue.feed(4, "Value 3.", False), [])
        self.assertEqual(queue.feed(4, "14. Next! ", False), ["Value 3.14.", "Next!"])
        self.assertEqual(queue.feed(4, "", True), [])

    def make_app(self):
        app = server.App.__new__(server.App)
        app._visual_turn = threading.local()
        app._visual_annotations_lock = threading.RLock()
        app._visual_annotations = {}
        app._paper_lock = threading.RLock()
        app._paper_answers = {}
        app._voice_turn_guard = threading.RLock()
        app.bus, app.history, app.brain, app.speaker = Mock(), Mock(), Mock(), Mock()
        app.history.current = "test"
        app.history.current_chat.return_value = {"id": "test"}
        app.history.lesson_rows.return_value = []
        app.speaker.say_segments.return_value = True
        app.push_state = Mock()
        return app

    def test_streamed_sentences_are_not_spoken_twice(self):
        app = self.make_app()
        def reply(*args, stream_callback, **kwargs):
            for piece in ("3.14", " tamam. ", "Next", " sentence"):
                stream_callback(piece)
            return "3.14 tamam. Next sentence"
        app.brain.handle.side_effect = reply
        app._reply_turn("Tell me", "chat", threading.Event())
        self.assertEqual([call.args[0] for call in app.speaker.say_segments.call_args_list],
                         [["3.14 tamam."], ["Next sentence"]])
        app.speaker.say.assert_not_called()

    def test_cancel_drops_pending_and_stops_queued_speech(self):
        app = self.make_app()
        cancel = threading.Event()
        def reply(*args, stream_callback, **kwargs):
            stream_callback("First. Pending")
            cancel.set()
            stream_callback(" late.")
            return "First. Pending"
        app.brain.handle.side_effect = reply
        self.assertEqual(app._reply_turn("Tell me", "chat", cancel), "")
        self.assertEqual(app.speaker.say_segments.call_count, 1)
        app.speaker.stop.assert_called_once()
        app.speaker.say.assert_not_called()

    def test_nonstream_and_disabled_voice(self):
        app = self.make_app()
        app.brain.handle.return_value = "Classic answer."
        app._reply_turn("Tell me", "chat", threading.Event())
        app.speaker.say.assert_called_once_with("Classic answer.")
        app = self.make_app()
        app._no_voice = True
        def reply(*args, stream_callback, **kwargs):
            stream_callback("First. ")
            return "First."
        app.brain.handle.side_effect = reply
        app._reply_turn("Tell me", "chat", threading.Event())
        app.speaker.say_segments.assert_not_called()

    def test_replaced_answer_stops_stream_and_speaks_final(self):
        app = self.make_app()
        def reply(*args, stream_callback, **kwargs):
            stream_callback("Ready. ")
            return "Please confirm the proposed action."
        app.brain.handle.side_effect = reply
        app._reply_turn("Tell me", "chat", threading.Event())
        app.speaker.stop.assert_called_once()
        app.speaker.say.assert_called_once_with("Please confirm the proposed action.")

    def test_lesson_keeps_playback_driven_segments(self):
        app = self.make_app()
        app._reply_turn("Solve 2x+3=11", "chat", threading.Event())
        session = app._active_lesson
        self.assertEqual(session.snapshot()["mode"], "play")
        self.assertEqual(len(app.speaker.say_segments.call_args.args[0]), 1)
        app.speaker.say.assert_not_called()


if __name__ == "__main__":
    unittest.main()
