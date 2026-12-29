from __future__ import annotations

import tempfile
import sys
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace

from core import lesson_recall


class MemoryFollowup(unittest.TestCase):
    def test_memory_followup(self):
        with tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parents[1] / ".codex-local") as directory:
            fixture = Path(directory) / "lessons.txt"
            fixture.write_text("Step 1: collect\nStep 2: divide\nStep 3: check", encoding="utf-8")
            rows = [{"thread": "a", "id": "one", "title": "Algebra",
                     "text": fixture.read_text(encoding="utf-8"), "private": "secret"}]
            self.assertEqual(lesson_recall.followup([], "new", "ikinci adımı açıkla"), [])
            self.assertEqual(lesson_recall.followup(rows, "b", "ikinci adımı açıkla"), [])
            selected = lesson_recall.followup(rows, "a", "ikinci adımı açıkla")
            self.assertEqual(selected, [{"id": "one", "title": "Algebra", "text": "Step 2: divide"}])

    def test_recent_bound_and_topic_change(self):
        rows = [{"thread": "a", "id": str(i), "title": str(i), "text": "x" * 1500}
                for i in range(4)]
        selected = lesson_recall.followup(rows, "a", "Explain that again")
        self.assertLessEqual(len(selected), 3)
        self.assertLessEqual(sum(len(row["text"]) + len(row["title"]) for row in selected), 2000)
        self.assertEqual(lesson_recall.followup(rows, "a", "What is the weather tomorrow?"), [])

    def test_no_invented_step_or_cross_thread(self):
        rows = [{"thread": "a", "id": "one", "text": "Step 1: collect"},
                {"thread": "b", "id": "two", "text": "Step 2: private"}]
        self.assertEqual(lesson_recall.followup(rows, "a", "ikinci adımı açıkla"), [])

    def test_runtime_step_selection_and_missing_step(self):
        sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "core"))
        import server

        rows = [{"thread": "a", "id": "one", "title": "Algebra",
                 "text": "2x = 8 — Subtract.\nx = 4 — Divide."}]
        app = server.App.__new__(server.App)
        app.history = SimpleNamespace(lesson_rows=lambda _thread: rows)
        app._paper_lock = threading.RLock()
        selected, prompt = app._recall_request("ikinci adımı açıkla", "a")
        self.assertIsNone(prompt)
        self.assertEqual(selected[0]["text"], "x = 4 — Divide.")
        self.assertEqual(app._recall_request("üçüncü adımı açıkla", "a"), ([], None))

    def test_context_limits_ids_and_text(self):
        rows = [{"thread": "a", "id": str(i), "title": "t" * 80, "text": "x" * 2000}
                for i in range(4)]
        result = lesson_recall.followup(rows, "a", "Explain that again")
        self.assertEqual([row["id"] for row in result], ["3", "2", "1"])
        self.assertLessEqual(sum(len(value) for row in result for value in row.values()), 2000)

    def test_generic_followup_keeps_last_three_steps(self):
        rows = [{"thread": "a", "id": "one", "title": "Algebra",
                 "text": "\n".join(f"Step {i}: item {i}" for i in range(1, 6))}]
        result = lesson_recall.followup(rows, "a", "Explain that again")
        self.assertEqual(result[0]["text"], "Step 3: item 3\nStep 4: item 4\nStep 5: item 5")

    def test_multiline_step_keeps_explanation(self):
        rows = [{"thread": "a", "id": "one", "title": "Algebra",
                 "text": "Step 1: Subtract\nRemove the constant.\n"
                         "Step 2: Divide\nDivide both sides by 2.\n"
                         "This isolates x.\nStep 3: Check\nSubstitute x."}]
        result = lesson_recall.followup(rows, "a", "Explain the second step")
        self.assertEqual(result[0]["text"], "Step 2: Divide\nDivide both sides by 2.\nThis isolates x.")

    def test_multiline_generic_drops_whole_old_steps(self):
        rows = [{"thread": "a", "id": "one", "title": "Algebra",
                 "text": "\n".join(f"Step {i}: item {i}\nExplanation {i}." for i in range(1, 6))}]
        result = lesson_recall.followup(rows, "a", "Explain that again")
        self.assertEqual(result[0]["text"],
                         "\n".join(f"Step {i}: item {i}\nExplanation {i}." for i in range(3, 6)))

    def test_multiline_step_excludes_summary(self):
        rows = [{"thread": "a", "id": "one", "title": "Algebra",
                 "text": "x + 2 = 4 — Start.\nUse the equation.\n"
                         "x = 2 — Subtract.\nSubtract two.\nAnswer: x = 2\nCheck: 2 + 2 = 4"}]
        result = lesson_recall.followup(rows, "a", "Explain the second step")
        self.assertEqual(result[0]["text"], "x = 2 — Subtract.\nSubtract two.")
