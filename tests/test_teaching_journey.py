from __future__ import annotations

from contextlib import nullcontext
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import test_lesson_session as lesson_fixture
import test_focus_question as focus_fixture
from core import history

server = lesson_fixture.server


class TeachingJourney(unittest.TestCase):
    def setUp(self):
        lesson_fixture.LessonIntegration.setUp(self)
        self.folder = tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parents[1] / ".codex-local" / "qa")
        self.addCleanup(self.folder.cleanup)
        self.path = Path(self.folder.name)
        for p in (patch.object(history, "PATH", self.path / "history.json"),
                  patch.object(history.config, "DATA_DIR", self.path),
                  patch.object(server.visual_notes, "NOTES_FILE", self.path / "notes.json")):
            p.start()
            self.addCleanup(p.stop)
        self.app.history = history.History(recall_enabled=True)
        self.thread = self.app.history.current_chat()["id"]
        self.app._recall_lock = threading.RLock()

    def control(self, command):
        session = self.app._active_lesson
        handler = server.Handler.__new__(server.Handler)
        handler.path, handler.app = "/api/lesson/control", self.app
        handler._trusted_local_request = Mock(return_value=True)
        handler._authorized_api = Mock(return_value=True)
        handler._json = Mock()
        handler._body = Mock(return_value={"card_id": session.card_id,
                                          "epoch": session.snapshot()["epoch"], "command": command})
        handler.do_POST()
        return handler._json.call_args.args[0]["lesson"]

    def test_selected_triangle_lesson_round_trip(self):
        candidates = [
            {"text": "Solve 2x+3=11", "box": [.1, .1, .8, .3]},
            {"text": "Find the area of a right triangle with legs 3 and 4 and hypotenuse 5", "box": [.1, .5, .8, .8]},
        ]
        with focus_fixture.Contract().selected_agent(candidates) as (agent, model, selection, capture):
            model.using_thread.return_value = nullcontext()
            self.app.brain = agent
            self.app.cfg = agent.cfg
            agent.on_event.side_effect = self.app._on_brain_event
            ask = lambda text, selection=None: self.app._reply_turn(
                text, "companion", threading.Event(), selection)
            self.assertIn("Choose one by number", ask("Solve this", selection))
            answer = ask("2")
            self.assertIn("6 square units", answer)
            self.assertEqual(len(self.app.current_visual_annotations()["items"]), 1)
            model.vision.assert_called_once()
            capture.assert_not_called()
            session = self.app._active_lesson
            card = server.visual_notes.get_card(session.card_id)
            self.assertTrue(card)
            kinds = {item["kind"] for item in card["visual_items"]}
            self.assertTrue({"scene2d", "math_lesson"} <= kinds)
            lesson = next(item for item in card["visual_items"] if item["kind"] == "math_lesson")
            scene = next(item["scene"] for item in card["visual_items"] if item["kind"] == "scene2d")
            plan = self.app._card_speech[card["id"]]
            self.assertEqual(len(plan.segments), len(lesson["steps"]) + 2)
            self.assertEqual(lesson["answer"], "6")
            self.assertTrue(lesson["check"])
            altitude = next(s for s in scene["shapes"] if s.get("dashed"))
            self.assertEqual(altitude["step"], 1)
            self.control("pause")
            second = self.control("next")
            self.assertEqual(second["index"], 1)
            progress = self.app.card_speech_progress(card["id"])
            scene_index = next(i for i, item in enumerate(card["visual_items"]) if item["kind"] == "scene2d")
            self.assertGreater(progress["scenes"][scene_index]["step_count"], altitude["step"])
            state = self.control("back")
            self.assertEqual(state["index"], 0)
            self.assertLessEqual(self.app.card_speech_progress(card["id"])["scenes"][scene_index]["step_count"],
                                 altitude["step"])
            explanation = self.control("explain")["explanation"]
            self.assertTrue(explanation)
            note = self.app.save_visual_note({"card_id": card["id"], "title": "Triangle",
                "strokes": [], "visual_items": card["visual_items"], "body": "", "remember_lesson": True})
            self.assertTrue(note["lesson_linked"])
            self.assertEqual(server.visual_notes.get_note(note["id"])["visual_items"], card["visual_items"])
            self.assertEqual(self.app.recalled_visual_note(self.thread)["id"], note["id"])
            with patch.object(focus_fixture.brain.viewport_guard, "stamp", return_value="changed"):
                self.assertEqual(self.app.current_visual_annotations()["items"], [])
            self.app.history = history.History(recall_enabled=True)
            self.app.history.select(self.thread)
            self.assertEqual(self.app.recalled_visual_note(self.thread)["visual_items"], card["visual_items"])
            self.app.history.new_chat()
            self.assertIsNone(self.app.recalled_visual_note(self.app.history.current))
            self.assertEqual(self.app.history.lesson_rows(self.app.history.current), [])

    def test_stale_view_and_denied_capture(self):
        candidates = [{"text": "Find the area of a right triangle with legs 3 and 4", "box": [0, 0, .8, .3]},
                      {"text": "Solve 2x+3=11", "box": [0, .5, .8, .8]}]
        with focus_fixture.Contract().selected_agent(candidates) as (agent, model, selection, capture):
            model.using_thread.return_value = nullcontext()
            self.app.brain = agent
            self.app.cfg = agent.cfg
            agent.on_event.side_effect = self.app._on_brain_event
            agent.cfg["screen_context_consent"] = False
            self.app._reply_turn("Solve this", "companion", threading.Event(), selection)
            model.vision.assert_not_called()
            capture.assert_not_called()
            agent.cfg["screen_context_consent"] = True
            self.app._reply_turn("Solve this", "companion", threading.Event(), selection)
            with patch.object(focus_fixture.brain.viewport_guard, "stamp", return_value="changed"):
                answer = self.app._reply_turn("1", "companion", threading.Event())
            self.assertIn("changed", answer)
            self.assertIsNone(getattr(self.app, "_active_lesson", None))
            model.vision.assert_called_once()
            capture.assert_not_called()

    def test_explicit_hypotenuse_is_checked(self):
        from core import geometry_steps
        request = "Find the area of a right triangle with legs 3 and 4 and hypotenuse "
        lesson, scene = geometry_steps.solve_lesson(request + "5")
        self.assertEqual(lesson["answer"], "6")
        self.assertIsNone(geometry_steps.solve_lesson(request + "7"))
        self.assertIsNone(geometry_steps.solve_lesson("Find the area of a 3-4-5 triangle"))
        damaged = dict(lesson, answer="7")
        self.assertIsNone(server.math_teaching.validate_lesson(damaged))

    def test_single_crop_and_typed_geometry_use_same_verified_steps(self):
        request = "Find the area of a right triangle with legs 3 and 4 and hypotenuse 5"
        candidates = [{"text": request, "box": [.1, .2, .8, .4]}]
        with focus_fixture.Contract().selected_agent(candidates) as (agent, model, selection, capture):
            model.using_thread.return_value = nullcontext()
            self.app.brain, self.app.cfg = agent, agent.cfg
            agent.on_event.side_effect = self.app._on_brain_event
            answer = self.app._reply_turn("Solve this", "companion", threading.Event(), selection)
            self.assertIn("Area = 6 square units", answer)
            card = server.visual_notes.get_card(self.app._active_lesson.card_id)
            lesson = next(item for item in card["visual_items"] if item["kind"] == "math_lesson")
            self.control("next")
            state = self.control("next")
            self.assertEqual(state["index"], 2)
            self.assertIn("rectangle", self.control("explain")["explanation"])
            typed = self.app._reply_turn(request, "chat", threading.Event())
            self.assertEqual(typed, answer)
            typed_card = server.visual_notes.get_card(self.app._active_lesson.card_id)
            self.assertEqual(next(item for item in typed_card["visual_items"]
                                  if item["kind"] == "math_lesson"), lesson)
            model.vision.assert_called_once()
            capture.assert_not_called()
