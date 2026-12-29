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
import brain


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
        app._reply_turn("Tell me about clouds", "chat", threading.Event())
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
        self.assertEqual(app.speaker.say_segments.call_count, 0)
        app.speaker.stop.assert_not_called()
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
        app.speaker.say_segments.assert_not_called()
        app.speaker.stop.assert_not_called()
        app.speaker.say.assert_called_once_with("Please confirm the proposed action.")

    def test_completed_stream_does_not_stop_unrelated_speech(self):
        app = self.make_app()
        turn = app._begin_speech_turn()
        self.assertTrue(app._queue_stream_sentence(turn, "First.", threading.Event()))
        finish = app.speaker.say_segments.call_args.args[2]
        finish(0, True)
        app._begin_speech_turn()
        app.speaker.stop.assert_not_called()

    def test_old_completion_cannot_clear_new_owner(self):
        app = self.make_app()
        first = app._begin_speech_turn()
        app._queue_stream_sentence(first, "First.", threading.Event())
        finish = app.speaker.say_segments.call_args.args[2]
        second = app._begin_speech_turn()
        app._queue_stream_sentence(second, "Second.", threading.Event())
        finish(0, True)
        self.assertEqual(app._stream_speech_owner, second)

    def test_action_capable_chat_waits_for_final(self):
        app = self.make_app()
        def reply(*args, stream_callback, **kwargs):
            stream_callback("Ready. ")
            app.speaker.say_segments.assert_not_called()
            return "Please confirm the proposed action."
        app.brain.handle.side_effect = reply
        app._reply_turn("Please do it", "chat", threading.Event())
        app.speaker.say.assert_called_once_with("Please confirm the proposed action.")

    def test_information_route_cannot_propose_an_action(self):
        with patch.object(brain.memory, "as_prompt", return_value=""):
            routed = brain.Brain({"provider": "openai", "openai_url": "http://localhost:1234/v1"})
        with patch.object(routed.llm, "stream_text", return_value=iter([
                "Clouds form. ", '[[ACTION]] {"name":"close_app","args":{"app":"chrome"}}'
        ])) as stream:
            visible = []
            result = routed.handle("Tell me about clouds", cancel_event=threading.Event(),
                                   stream_callback=visible.append)
        stream.assert_called_once_with("Tell me about clouds", unittest.mock.ANY, text_only=True)
        self.assertEqual(result, "Clouds form.")
        self.assertEqual("".join(visible).strip(), result)
        self.assertIsNone(routed._model_proposal)

    def test_interrupted_information_stops_early_speech(self):
        app = self.make_app()
        def reply(*args, stream_callback, **kwargs):
            stream_callback("Clouds form. ")
            app.speaker.say_segments.assert_called_once()
            return "The model connection ended before the answer was complete. Please try again."
        app.brain.handle.side_effect = reply
        app._reply_turn("Tell me about clouds", "chat", threading.Event())
        app.speaker.stop.assert_called_once()
        app.speaker.say.assert_called_once()

    def test_information_classifier_excludes_mixed_actions(self):
        self.assertTrue(brain.is_plain_information_request("Bulutlar nedir?"))
        self.assertFalse(brain.is_plain_information_request("Explain clouds and then open Chrome"))
        self.assertFalse(brain.is_plain_information_request("Tell me about clouds. Close Chrome."))

    def test_lesson_keeps_playback_driven_segments(self):
        app = self.make_app()
        app._reply_turn("Solve 2x+3=11", "chat", threading.Event())
        session = app._active_lesson
        self.assertEqual(session.snapshot()["mode"], "play")
        self.assertEqual(len(app.speaker.say_segments.call_args.args[0]), 1)
        app.speaker.say.assert_not_called()


if __name__ == "__main__":
    unittest.main()
