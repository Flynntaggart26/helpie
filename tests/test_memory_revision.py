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
