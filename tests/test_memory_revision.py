from __future__ import annotations

import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "core"))

import history
import server
import visual_notes


class MemoryRevision(unittest.TestCase):
    def test_retired_card_stops_lesson_and_rejects_controls_and_progress(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp)
            with patch.object(history, "PATH", path / "history.json"), \
                    patch.object(history.config, "DATA_DIR", path), \
                    patch.object(visual_notes, "NOTES_FILE", path / "notes.json"), \
                    patch.object(visual_notes, "_cards", {}):
                app = server.App.__new__(server.App)
                app.history = history.History()
                app._recall_lock = threading.RLock()
                app._paper_lock = threading.Lock()
                app._speech_schedule_lock = threading.RLock()
                app._ensure_speech_sync = Mock()
                app._paper_answers, app._response_cards = {}, {}
                app.bus = Mock()
                note = visual_notes.save_note("", "Lesson", [], body="Old")
                card = visual_notes.create_card("Lesson", "Old", note_id=note["id"],
                                                thread=app.history.new_chat()["id"])
                session = server.lesson_session.LessonSession(2, Mock(return_value=True), Mock())
                session.card_id = card["id"]
                session.lesson = {"expression": "x+1=2", "steps": [{"equation": "x=1", "why": "Subtract 1."}]}
                app._active_lesson = session
                session.command("play", 0)
                app.delete_visual_note(note["id"])
                self.assertIsNone(app._active_lesson)
                self.assertEqual(session.snapshot()["mode"], "stop")
                handler = server.Handler.__new__(server.Handler)
                handler.app = app
                handler._trusted_local_request = handler._authorized_api = Mock(return_value=True)
                handler._json = Mock()
                handler.path = "/api/note-cards/" + card["id"] + "/progress"
                handler.do_GET()
                self.assertEqual(handler._json.call_args.args[1], 404)
                # Even a stale session reference cannot serve an explanation.
                app._active_lesson = session
                handler.path = "/api/lesson/control"
                handler._body = Mock(return_value={"card_id": card["id"], "command": "explain",
                                                   "epoch": session.snapshot()["epoch"]})
                handler.do_POST()
                self.assertEqual(handler._json.call_args.args[1], 404)

    def test_reopened_card_is_retired_when_saved_note_changes(self):
        for mutation in ("edit", "delete"):
            with self.subTest(mutation=mutation), tempfile.TemporaryDirectory() as tmp:
                path = Path(tmp)
                with patch.object(history, "PATH", path / "history.json"), \
                        patch.object(history.config, "DATA_DIR", path), \
                        patch.object(visual_notes, "NOTES_FILE", path / "notes.json"), \
                        patch.object(visual_notes, "_cards", {}), \
                        patch.object(server.desktop_shell, "request", return_value=True), \
                        patch.object(server.audit, "log"):
                    app = server.App.__new__(server.App)
                    app.history = history.History()
                    app._recall_lock = threading.RLock()
                    app._paper_lock = threading.Lock()
                    app._speech_schedule_lock = threading.RLock()
                    app._ensure_speech_sync = Mock()
                    app.bus = Mock()
                    thread = app.history.new_chat()["id"]
                    answer = {"title": "Lesson", "body": "Old"}
                    app._paper_answer, app._paper_thread = answer, thread
                    app._paper_answers = {"response": (thread, answer)}
                    app._response_cards = {}
                    self.assertTrue(app.open_response_card("response"))
                    original = app._response_cards["response"]
                    note = app.save_visual_note({"card_id": original, "title": "Lesson",
                                                 "body": "Old", "strokes": []})
                    app.discard_paper_card(original)
                    self.assertTrue(app.open_response_card("response"))
                    reopened = app._response_cards["response"]
                    self.assertNotEqual(original, reopened)
                    handler = server.Handler.__new__(server.Handler)
                    handler.app, handler.path = app, "/api/note-cards/" + reopened
                    handler._trusted_local_request = handler._authorized_api = Mock(return_value=True)
                    handler._json = Mock()
                    handler.do_GET()
                    self.assertEqual(handler._json.call_args.args[0]["card"]["id"], reopened)
                    app.bus.push.reset_mock()
                    if mutation == "edit":
                        app.save_visual_note({"id": note["id"], "title": "Edited",
                                              "body": "New", "strokes": []})
                    else:
                        self.assertTrue(app.delete_visual_note(note["id"]))
                    handler.do_GET()
                    self.assertEqual(handler._json.call_args.args[1], 404)
                    self.assertIsNone(history.resolve_card(thread, reopened, 1))
                    app.bus.push.assert_any_call({"type": "card_invalidated", "card_id": reopened, "revision": 1})

    def test_latest_card_keeps_response_link_when_saved_and_closed(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp)
            with patch.object(history, "PATH", path / "history.json"), \
                    patch.object(history.config, "DATA_DIR", path), \
                    patch.object(visual_notes, "NOTES_FILE", path / "notes.json"), \
                    patch.object(visual_notes, "_cards", {}), \
                    patch.object(server.desktop_shell, "request", return_value=True), \
                    patch.object(server.audit, "log"):
                app = server.App.__new__(server.App)
                app.history = history.History()
                app._recall_lock = threading.RLock()
                app._paper_lock = threading.Lock()
                app._speech_schedule_lock = threading.RLock()
                app._ensure_speech_sync = Mock()
                app.bus = Mock()
                thread = app.history.new_chat()["id"]
                answer = {"title": "Lesson", "body": "Old"}
                app._paper_answer, app._paper_thread = answer, thread
                app._paper_answers = {"response": (thread, answer)}
                app._response_cards = {}
                handler = server.Handler.__new__(server.Handler)
                handler.app, handler.path = app, "/api/note-cards/open"
                handler._trusted_local_request = handler._authorized_api = Mock(return_value=True)
                handler._body, handler._json = Mock(return_value={"latest": True}), Mock()
                handler.do_POST()
                ident = app._response_cards["response"]
                self.assertEqual(visual_notes.get_card(ident)["response_id"], "response")
                note = app.save_visual_note({"card_id": ident, "title": "Lesson",
                                             "body": "Old", "strokes": []})
                app.discard_paper_card(ident)
                app.save_visual_note({"id": note["id"], "title": "Edited", "body": "New", "strokes": []})
                self.assertIsNone(app.open_response_card("response"))
                handler.do_POST()
                self.assertEqual(handler._json.call_args.args[1], 404)

    def test_closed_card_note_mutation_cannot_reopen_retained_answer(self):
        for mutation in ("edit", "delete"):
            with self.subTest(mutation=mutation), tempfile.TemporaryDirectory() as tmp:
                path = Path(tmp)
                with patch.object(history, "PATH", path / "history.json"), \
                        patch.object(history.config, "DATA_DIR", path), \
                        patch.object(visual_notes, "NOTES_FILE", path / "notes.json"), \
                        patch.object(visual_notes, "_cards", {}):
                    app = server.App.__new__(server.App)
                    app.history = history.History(recall_enabled=True)
                    app._recall_lock = threading.RLock()
                    app._paper_lock = threading.Lock()
                    app._speech_schedule_lock = threading.RLock()
                    app._ensure_speech_sync = Mock()
                    app.bus, app.present_card = Mock(), Mock(return_value=True)
                    thread = app.history.new_chat()["id"]
                    answer = {"title": "Lesson", "body": "Old"}
                    app._paper_answer, app._paper_thread = answer, thread
                    app._paper_answers = {"response": (thread, answer)}
                    card = visual_notes.create_card("Lesson", "Old", thread=thread,
                                                    response_id="response", turn=1)
                    app._response_cards = {"response": card["id"]}
                    note = app.save_visual_note({"card_id": card["id"], "title": "Lesson",
                                                 "body": "Old", "strokes": []})
                    app.discard_paper_card(card["id"])
                    self.assertTrue(app.open_response_card("response"))
                    app.present_card.reset_mock()
                    if mutation == "edit":
                        app.save_visual_note({"id": note["id"], "title": "Edited",
                                              "body": "New", "strokes": []})
                    else:
                        self.assertTrue(app.delete_visual_note(note["id"]))
                    self.assertIsNone(app.open_response_card("response"))
                    app.present_card.assert_not_called()
                    handler = server.Handler.__new__(server.Handler)
                    handler.app, handler.path = app, "/api/note-cards/open"
                    handler._trusted_local_request = handler._authorized_api = Mock(return_value=True)
                    handler._body = Mock(return_value={"latest": True})
                    handler._json = Mock()
                    handler.do_POST()
                    self.assertEqual(handler._json.call_args.args[1], 404)
                    app.present_card.assert_not_called()

    def test_memory_revision(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp)
            with patch.object(history, "PATH", path / "history.json"), \
                    patch.object(history.config, "DATA_DIR", path), \
                    patch.object(visual_notes, "NOTES_FILE", path / "notes.json"), \
                    patch.object(visual_notes, "_cards", {}):
                app = server.App.__new__(server.App)
                app.history = history.History(recall_enabled=True)
                app._recall_lock = threading.RLock()
                app._paper_lock = threading.Lock()
                app.bus = Mock()
                thread = app.history.new_chat()["id"]
                card = visual_notes.create_card("Lesson", "Synthetic", thread=thread,
                                                response_id="answer", turn=1)
                ident = card["id"]
                answer = {"title": "Lesson", "body": "Synthetic"}
                app._paper_answer, app._paper_thread = answer, thread
                app._paper_answers = {"answer": (thread, answer)}
                app._response_cards = {"answer": ident}
                self.assertIsNone(history.resolve_card("new", "deleted", 1))
                self.assertEqual(history.resolve_card(thread, ident, 1)["body"], "Synthetic")
                self.assertIsNone(history.resolve_card(thread, ident, 0))
                self.assertIsNone(history.resolve_card("other", ident, 1))
                self.assertIsNone(history.resolve_card(thread, ident, True))
                with patch.object(server.desktop_shell, "request", return_value=True) as open_card, \
                        patch.object(server.audit, "log"):
                    self.assertTrue(app.open_response_card("answer", card_id=ident, revision=1))
                    self.assertIsNone(app.open_response_card("answer", card_id=ident, revision=2))
                    open_card.assert_called_once()

                note = app.save_visual_note({"card_id": ident, "title": "Lesson",
                                             "body": "Synthetic", "strokes": []})
                app.save_visual_note({"card_id": ident, "id": note["id"], "title": "Edited",
                                      "body": "New", "strokes": []})
                self.assertIsNone(history.resolve_card(thread, ident, 1))
                self.assertTrue(app.bus.push.called)
                with patch.object(server.desktop_shell, "request") as open_card:
                    self.assertIsNone(app.open_response_card("answer", card_id=ident, revision=1))
                    self.assertIsNone(app.open_response_card("answer"))
                    open_card.assert_not_called()
                new_card = visual_notes.create_card("Edited", "New", note_id=note["id"], thread=thread)
                self.assertIsNotNone(history.resolve_card(thread, new_card["id"], 1))
                self.assertTrue(app.delete_visual_note(note["id"]))
                self.assertIsNone(history.resolve_card(thread, new_card["id"], 1))

                other = visual_notes.create_card("Other", "Synthetic", thread=thread)
                app.history.new_chat()
                self.assertIsNone(app.resolve_live_card(thread, other["id"], 1))
                self.assertIsNone(app.resolve_live_card(app.history.current, other["id"], 1))
                visual_notes.discard_card(other["id"])
                self.assertIsNone(history.resolve_card(thread, other["id"], 1))


if __name__ == "__main__":
    unittest.main()
