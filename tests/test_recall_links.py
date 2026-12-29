from __future__ import annotations

import tempfile
import os
import sys
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "core"))
from core.recall_links import resolve
import history
import visual_notes


class Contract(unittest.TestCase):
    def test_history_replace_retries_only_permission_errors(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(history, "PATH", Path(tmp) / "history.json"), \
                patch.object(history.config, "DATA_DIR", Path(tmp)):
            store = history.History(recall_enabled=True)
            replace = os.replace
            attempts = []

            def transient(source, target):
                attempts.append(1)
                if len(attempts) < 3:
                    raise PermissionError("temporary lock")
                return replace(source, target)

            with patch.object(os, "replace", transient), patch("time.sleep"):
                store._save(strict=True)
            self.assertEqual(len(attempts), 3)
            self.assertTrue(history.PATH.exists())
            with patch.object(os, "replace", side_effect=PermissionError("locked")) as failing, patch("time.sleep"):
                with self.assertRaises(PermissionError):
                    store._save(strict=True)
                self.assertLessEqual(failing.call_count, 5)
            with patch.object(os, "replace", side_effect=OSError("other")) as failing, patch("time.sleep"):
                with self.assertRaises(OSError):
                    store._save(strict=True)
                self.assertEqual(failing.call_count, 1)

    def test_paper_response_cannot_cross_chats(self):
        import threading
        import server
        import test_lesson_session

        test_lesson_session.LessonIntegration.setUp(self)
        self.app._reply_turn("Synthetic question", "chat", threading.Event())
        response_id = next(iter(self.app._paper_answers))
        handler = server.Handler.__new__(server.Handler)
        handler.app = self.app
        handler._trusted_local_request = Mock(return_value=True)
        handler._authorized_api = Mock(return_value=True)
        handler._body = Mock(return_value={"response_id": response_id})
        handler._json = Mock()
        handler.path = "/api/note-cards/open"
        self.app.present_card = Mock(return_value=True)
        self.app.history.current = "other-chat"
        handler.do_POST()
        self.app.present_card.assert_not_called()
        self.assertEqual(handler._json.call_args.args[1], 404)

        self.app.history.current = "test-thread"
        handler.do_POST()
        self.assertEqual(self.app.present_card.call_args.kwargs["thread"], "test-thread")

    def test_card_origin_is_explicit(self):
        import threading
        import server

        app = server.App.__new__(server.App)
        app.history = Mock(current="chat-a")
        app._visual_turn = threading.local()
        app._paper_lock = threading.RLock()
        with patch.object(visual_notes, "_cards", {}), \
                patch.object(server.desktop_shell, "request", return_value=True), \
                patch.object(server.audit, "log"):
            self.assertTrue(app.present_card("Lesson", "Text", thread="chat-a"))
            self.assertEqual(next(iter(visual_notes._cards.values()))[1]["thread"], "chat-a")
            app.history.current = "chat-b"
            self.assertFalse(app.present_card("Lesson", "Text", thread="chat-a"))
            self.assertTrue(app.present_card("Notebook", "Text"))
            self.assertNotIn("thread", list(visual_notes._cards.values())[-1][1])

    def test_recall_links(self):
        self.assertIsNone(resolve({"a": "n"}, "a", set()))
        self.assertEqual(resolve({"a": "n"}, "a", {"n"}), "n")
        self.assertIsNone(resolve({}, "a", {"n"}))
        self.assertIsNone(resolve({"a": "n"}, "b", {"n"}))

    def test_recall_links_1(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(history, "PATH", Path(tmp) / "history.json"), \
                patch.object(history.config, "DATA_DIR", Path(tmp)):
            store = history.History(recall_enabled=True)
            a = store.new_chat()["id"]
            store.append("user", "First chat")
            b = store.new_chat()["id"]
            store.append("user", "Second chat")
            self.assertTrue(store.remember_note(a, "n"))
            self.assertIsNone(store.recalled_note(b, {"n"}))
            store.forget_note("n")
            reopened = history.History(recall_enabled=True)
            self.assertIsNone(reopened.recalled_note(a, {"n"}))

    def test_recall_links_2(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(history, "PATH", Path(tmp) / "history.json"), \
                patch.object(history.config, "DATA_DIR", Path(tmp)):
            store = history.History(recall_enabled=True)
            a = store.new_chat()["id"]
            store.append("user", "First chat")
            store.remember_note(a, "n")
            self.assertEqual(history.History(recall_enabled=True).recalled_note(a, {"n"}), "n")
            closed = history.History(recall_enabled=False)
            self.assertIsNone(closed.recalled_note(a, {"n"}))
            closed.set_recall_enabled(True)
            self.assertIsNone(closed.recalled_note(a, {"n"}))
            self.assertIsNone(history.History(recall_enabled=True).recalled_note(a, {"n"}))

    def test_real_save_delete_and_chat_switch(self):
        import threading
        import server

        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp)
            with patch.object(history, "PATH", path / "history.json"), \
                    patch.object(history.config, "DATA_DIR", path), \
                    patch.object(visual_notes, "NOTES_FILE", path / "visual_notes.json"), \
                    patch.object(visual_notes, "_cards", {}):
                app = server.App.__new__(server.App)
                app._recall_lock = threading.RLock()
                app.bus = Mock()
                app.present_card = Mock(return_value=True)
                app.history = history.History(recall_enabled=True)
                a = app.history.new_chat()["id"]
                app.history.append("user", "Synthetic lesson")
                card = visual_notes.create_card("Lesson", "Synthetic text", thread=a)
                body = {"card_id": card["id"], "title": "Lesson", "body": "Synthetic text",
                        "strokes": [], "remember_lesson": True}
                note = app.save_visual_note(body)
                self.assertEqual(app.recalled_visual_note(a)["id"], note["id"])
                handler = server.Handler.__new__(server.Handler)
                handler.app = app
                handler._trusted_local_request = Mock(return_value=True)
                handler._authorized_api = Mock(return_value=True)
                handler._json = Mock()
                handler.path = "/api/recall/reopen"
                handler._body = Mock(return_value={"thread": a, "note_id": note["id"]})
                with patch.object(server.audit, "log"):
                    handler.do_POST()
                app.present_card.assert_called_once()
                self.assertEqual(app.present_card.call_args.args[-1], note["id"])
                b = app.history.new_chat()["id"]
                self.assertIsNone(app.recalled_visual_note(b))
                with self.assertRaises(ValueError):
                    app.save_visual_note({**body, "id": note["id"]})
                app.history.select(a)
                handler.path = "/api/recall/forget"
                with patch.object(server.audit, "log"):
                    handler.do_POST()
                self.assertIsNone(app.recalled_visual_note(a))
                self.assertIsNotNone(visual_notes.get_note(note["id"]))
                app.save_visual_note({**body, "id": note["id"]})
                self.assertTrue(app.delete_visual_note(note["id"]))
                self.assertIsNone(app.recalled_visual_note(a))
                self.assertIsNone(history.History(recall_enabled=True).recalled_note(a, {note["id"]}))
