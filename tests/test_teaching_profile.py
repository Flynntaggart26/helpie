from __future__ import annotations

import sys
import os
import json
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import Mock, patch
from contextlib import ExitStack

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "core"))

import math_teaching
import config
import speech_sync
import voice
import test_lesson_session as lesson_fixture
from teaching_profile import normalize, present


class Contract(unittest.TestCase):
    def test_teaching_profile(self):
        self.assertEqual(normalize({}), dict(level="standard", detail="guided",
                                             paper="lined", motion="system"))
        self.assertEqual(normalize({"level": "?", "capture": True}), normalize({}))
        self.assertEqual(normalize({"level": "beginner"})["level"], "beginner")

    def test_teaching_profile_1(self):
        import config
        self.assertEqual(normalize(None), config.DEFAULTS["teaching_v1"])

    def test_teaching_profile_2(self):
        raw = {"level": [], "detail": "bad", "paper": "bad", "motion": "bad"}
        original = raw.copy()
        self.assertEqual(normalize(raw), normalize({}))
        self.assertEqual(raw, original)

    def test_teaching_profile_3(self):
        self.assertEqual(normalize({"level": "advanced", "screen_context_consent": True,
                                    "capture": True}),
                         dict(normalize({}), level="advanced"))

    def test_presented_lesson_preserves_solution_and_validates(self):
        original = math_teaching.solve_request("2x+3=11")
        for level in ("beginner", "standard", "advanced"):
            for detail in ("brief", "guided"):
                lesson = present(original, {"level": level, "detail": detail})
                self.assertEqual(lesson["answer"], "x = 4")
                self.assertEqual(lesson["check"], original["check"])
                self.assertEqual(math_teaching.validate_lesson(lesson), lesson)
        self.assertNotEqual(present(original, {"level": "beginner"})["steps"],
                            present(original, {"level": "advanced"})["steps"])

    def test_legacy_settings_and_save(self):
        with tempfile.TemporaryDirectory(dir=os.environ.get("HELPIE_DATA_DIR")) as folder:
            path = Path(folder)
            settings = path / "settings.json"
            settings.write_text(json.dumps({"user_name": "Test", "screen_context_consent": False,
                                            "teaching_v1": {"level": "broken", "capture": True}}),
                                encoding="utf-8")
            with patch.object(config, "DATA_DIR", path), patch.object(config, "SETTINGS_PATH", settings):
                cfg = config.load()
                self.assertEqual(cfg["user_name"], "Test")
                self.assertEqual(cfg["teaching_v1"], normalize({}))
                cfg["teaching_v1"] = {"level": "beginner", "capture": True}
                config.save(cfg)
                loaded = config.load()
            self.assertEqual(loaded["teaching_v1"], normalize({"level": "beginner"}))
            self.assertFalse(loaded["screen_context_consent"])

    def test_real_turn_uses_same_card_and_speech(self):
        lesson_fixture.LessonIntegration.setUp(self)
        self.app.cfg = {"teaching_v1": {"level": "beginner", "detail": "guided"}}
        answer = self.app._reply_turn("Solve 2x+3=11", "chat", threading.Event())
        session = self.app._active_lesson
        lesson = session.lesson
        self.assertEqual(lesson["answer"], "x = 4")
        self.assertIn("constant is a number without x", answer)
        self.assertIn(lesson["check"], answer)
        segments = lesson_fixture.server._math_segments(lesson)
        self.assertEqual(len(segments), len(lesson["steps"]) + 2)
        for step, (spoken, _, _) in zip(lesson["steps"], segments):
            self.assertIn(step["equation"], spoken)
            self.assertIn(step["why"], spoken)
        self.assertIn(lesson["check"], segments[-1][0])
        lesson_fixture.server.visual_notes.discard_card(session.card_id)

    def test_settings_cannot_grant_screen_access(self):
        server = lesson_fixture.server
        app = server.App.__new__(server.App)
        app.cfg = dict(config.DEFAULTS)
        app.brain, app.speaker = Mock(), Mock()
        app.speaker.cloud_consent = False
        app._live_capture_status = {"active": False}
        app._speech_schedule_lock = threading.RLock()
        app._ensure_speech_sync = Mock()
        app.public_cfg = Mock(side_effect=lambda: dict(app.cfg))
        with ExitStack() as stack:
            save = stack.enter_context(patch.object(config, "save"))
            stack.enter_context(patch.object(server.audit, "log"))
            for name in ("set_background_mode", "set_screen_context_consent", "set_screen_capture_target"):
                stack.enter_context(patch.object(server.actions, name))
            result = app.update_settings({"teaching_v1": {"level": "advanced", "capture": True},
                                          "screen_context_consent": False}, broadcast=False)
        self.assertEqual(result["teaching_v1"], normalize({"level": "advanced"}))
        self.assertFalse(result["screen_context_consent"])
        self.assertFalse(result["companion_live_view_consent"])
        save.assert_called_once()

    def test_negative_constant_explanation(self):
        lesson = math_teaching.solve_request("2x-3=11")
        for detail in ("guided", "brief"):
            shown = present(lesson, {"level": "beginner", "detail": detail})
            step = next(s for s in shown["steps"] if s["equation"] == "2x = 14")
            self.assertNotIn("Subtract", step["why"])
            self.assertIn("both sides", step["why"])
            self.assertEqual(shown["answer"], "x = 7")

    def test_long_speech_keeps_text_and_step_indices(self):
        lesson = {"steps": [{"equation": "x = 4", "why": "Reason. " * 40}],
                  "answer": "A" * 240, "check": "Check detail. " * 40}
        segments = speech_sync.math_segments(lesson)
        self.assertEqual(len(segments), 3)
        self.assertIn(lesson["answer"], segments[1][0])
        self.assertIn(lesson["check"], segments[2][0])
        starts, finishes = [], []
        entries = voice.Speaker._segment_entries([segments[2][0]], starts.append,
                                                  lambda i, ok: finishes.append((i, ok)))
        self.assertTrue(all(len(entry[0]) <= 220 for entry in entries))
        self.assertGreater(len(entries), 1)
        for _, start, finish in entries:
            if start:
                start("")
            if finish:
                finish(True)
        self.assertEqual(starts, [0])
        self.assertEqual(finishes, [(0, True)])
        finishes.clear()
        for index, (_, _, finish) in enumerate(entries):
            finish(index != 0)
        self.assertEqual(finishes, [(0, False)])

if __name__ == "__main__":
    unittest.main()
