from __future__ import annotations

import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "core"))
import visual_notes  # noqa: E402


class PaperCardTests(unittest.TestCase):
    def test_independent_transient_cards_do_not_write_notes(self):
        with patch.object(visual_notes, "_cards", {}), patch.object(visual_notes, "_write_unlocked") as write:
            one = visual_notes.create_card("First", "- One\n- Two\n- Three")
            two = visual_notes.create_card("Second", "x = 4", [
                {"kind": "equation", "x": 0.2, "y": 0.3, "text": "x = 4"}])
            self.assertNotEqual(one["id"], two["id"])
            visual_notes.discard_card(one["id"])
            self.assertIsNone(visual_notes.get_card(one["id"]))
            self.assertEqual(visual_notes.get_card(two["id"]), two)
            write.assert_not_called()

    def test_card_rejects_image_payloads_and_unbounded_text(self):
        with self.assertRaises(ValueError):
            visual_notes.create_card("Title", "Text", [{"kind": "equation", "x": .2,
                "y": .2, "text": "x", "image": "data:image/png;base64,private"}])
        with self.assertRaises(ValueError):
            visual_notes.create_card("Title", "x" * 8001)
        self.assertIsNone(visual_notes.get_card("../outside"))

    def test_saved_text_survives_legacy_editor_update(self):
        import tempfile
        with tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parents[1] / ".codex-local") as folder:
            with patch.object(visual_notes, "NOTES_FILE", Path(folder) / "notes.json"):
                note = visual_notes.save_note("", "Title", [], body="- One\n- Two")
                visual_notes.save_note(note["id"], "Edited", [])
                self.assertEqual(visual_notes.get_note(note["id"])["body"], "- One\n- Two")


if __name__ == "__main__":
    unittest.main()
