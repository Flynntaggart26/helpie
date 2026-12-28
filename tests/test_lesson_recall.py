from __future__ import annotations

import tempfile
import sys
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

from core.lesson_recall import recent

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "core"))


class Contract(unittest.TestCase):
    def test_lesson_recall_1(self):
        self.assertEqual(recent([{"thread": "b", "id": "2"}], "a"), [])

    def test_lesson_recall_2(self):
        self.assertEqual(recent([{"thread": "a", "id": "2", "deleted": True}], "a"), [])

    def test_lesson_recall_3(self):
        rows = ({"thread": "a", "id": str(i)} for i in range(20))
        self.assertEqual(recent(rows, "a"), ["19", "18", "17", "16", "15", "14"])

    def test_duplicates_and_invalid_threads(self):
        rows = [{"thread": "a", "id": "1"}, {"thread": "a", "id": "1"}]
        self.assertEqual(recent(rows, "a"), ["1"])
        self.assertEqual(recent([{"thread": "", "id": "x"}], ""), [])

    def test_context_is_bounded_and_chat_scoped(self):
        from core.lesson_recall import context
        rows = [{"thread": "a", "id": "1", "title": "Algebra", "text": "x" * 5000},
                {"thread": "b", "id": "2", "title": "Private", "text": "other"}]
        data = context(rows, "a")
        self.assertLessEqual(sum(len(row["text"]) for row in data), 2000)
        self.assertNotIn("other", str(data))

    def test_history_caller_persists_only_own_lesson_metadata(self):
        from core import history
        with tempfile.TemporaryDirectory(dir=".codex-local/qa") as tmp:
            path = Path(tmp)
            with patch.object(history, "PATH", path / "history.json"), patch.object(history.config, "DATA_DIR", path):
                store = history.History()
                a = store.new_chat()["id"]
                store.append("assistant", "First answer", lesson={"id": "one", "title": "Algebra"})
                b = store.new_chat()["id"]
                store.append("assistant", "Second answer", lesson={"id": "two", "title": "Geometry"})
                reloaded = history.History()
                self.assertEqual(recent(reloaded.lesson_rows(a), a), ["one"])
                self.assertEqual(recent(reloaded.lesson_rows(b), b), ["two"])
                reloaded.delete(a)
                self.assertEqual(reloaded.lesson_rows(a), [])

    def test_real_turn_scopes_choices_and_context(self):
        import test_lesson_session as fixture
        from core import history

        fixture.LessonIntegration.setUp(self)
        with tempfile.TemporaryDirectory(dir=".codex-local/qa") as tmp:
            path = Path(tmp)
            with patch.object(history, "PATH", path / "history.json"), patch.object(history.config, "DATA_DIR", path):
                self.app.history = history.History()
                a = self.app.history.current_chat()["id"]
                for question in ("Solve 2x+3=11", "Solve 3x+2=8"):
                    self.app._reply_turn(question, "chat", threading.Event())
                self.app.cancel_speech_presentation()
                answer = self.app._reply_turn("Explain that again", "chat", threading.Event())
                self.assertIn("Which lesson", answer)
                self.app._reply_turn("1", "chat", threading.Event())
                context = self.app.brain.handle.call_args.kwargs["lesson_context"]
                self.assertEqual(len(context), 1)
                self.assertIn("3x", context[0]["title"])
                self.app._reply_turn("Explain that again", "chat", threading.Event())
                self.app._reply_turn("2x+3=11", "chat", threading.Event())
                context = self.app.brain.handle.call_args.kwargs["lesson_context"]
                self.assertIn("2x", context[0]["title"])
                b = self.app.history.new_chat()["id"]
                self.app._reply_turn("Explain that again", "chat", threading.Event())
                self.assertNotIn("lesson_context", self.app.brain.handle.call_args.kwargs)
                self.assertEqual(self.app.history.lesson_rows(b), [])
                self.assertEqual(len(self.app.history.lesson_rows(a)), 2)

    def test_provider_context_is_transient_data(self):
        from llm import Brain
        model = Brain("synthetic")
        captured = []
        def fake_provider():
            captured.append(model._system())
            return "Synthetic response"
        with patch.object(model, "_gemini", side_effect=fake_provider):
            model.chat("Explain that again", lesson_context=[{"title": "Algebra", "text": "quoted"}])
            model.chat("New question")
        self.assertIn("quoted", captured[0])
        self.assertNotIn("quoted", captured[1])
        self.assertNotIn("quoted", str(model.history))

    def test_inflight_provider_cannot_write_into_another_chat(self):
        from llm import Brain
        model = Brain("synthetic")
        started, release = threading.Event(), threading.Event()
        payloads = []
        def provider(payload, **_kwargs):
            payloads.append(payload)
            if payload["contents"][0]["parts"][0]["text"] == "First chat":
                started.set()
                release.wait(3)
                return "First answer"
            return "Second answer"
        def first():
            with model.using_thread("a"):
                model.chat("First chat")
        with patch.object(model, "_gemini_request", side_effect=provider):
            worker = threading.Thread(target=first)
            worker.start()
            self.assertTrue(started.wait(3))
            model.reset()
            with model.using_thread("b"):
                model.chat("Second chat")
            release.set()
            worker.join(3)
            self.assertFalse(worker.is_alive())
            with model.using_thread("b"):
                model.chat("Follow up")
                self.assertNotIn("First", str(model.history))
        self.assertNotIn("First", str(payloads[-1]))
