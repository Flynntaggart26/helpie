from __future__ import annotations

import json
import sys
import threading
import unittest
from contextlib import ExitStack, contextmanager
from pathlib import Path
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "core"))

import brain
from core.focus_question import choose, read_candidates
from screen_fixtures import DISPLAY, screen_frame


class Contract(unittest.TestCase):
    @contextmanager
    def selected_agent(self, candidates):
        import shell
        import screen_grounding

        image, metadata = screen_frame()
        viewport = (0, 0, 0, 400, 300)
        info = screen_grounding.frame_info(image, metadata, (10, 20), DISPLAY)
        info["viewport"] = viewport
        selection = {"status": "selected", "bounds": DISPLAY[1], "region": (30, 50, 200, 150),
                     "window": (10, 20), "crop": b"synthetic crop", "frame_info": info,
                     "valid": lambda: True}
        model = Mock(available=True, provider="ollama")
        model.vision.return_value = '[[HELPIE_QUESTIONS]]' + json.dumps(
            {"complete": True, "candidates": candidates})
        with ExitStack() as stack:
            for obj, name, value in (
                (brain, "LlmBrain", model), (brain.memory, "as_prompt", ""),
                (brain.actions, "selected_region_is_owned", True),
                (brain.actions, "selected_window_primary_display", DISPLAY),
                (brain.viewport_guard, "stamp", viewport),
                (shell, "live_capture_status", {"companion_active": True}),
            ):
                stack.enter_context(patch.object(obj, name, return_value=value))
            capture = stack.enter_context(patch.object(shell, "capture_primary_once"))
            agent = brain.Brain({"screen_context_consent": True, "companion_live_view_consent": True})
            agent.on_event = Mock()
            yield agent, model, selection, capture

    def test_focus_question(self):
        self.assertIsNone(choose(["x=1", "x=2"], True))
        self.assertIsNone(choose(["x=1"], False))
        self.assertEqual(choose(["x=1"], True), "x=1")

    def test_focus_question_1(self):
        candidates = ["x=1", "x=2"]
        self.assertIsNone(choose(candidates, True))
        self.assertEqual(candidates, ["x=1", "x=2"])

    def test_focus_question_2(self):
        self.assertIsNone(choose(["x=1"], False))

    def test_selected_crop_consent_and_local_solution(self):
        import shell
        import screen_grounding

        image, metadata = screen_frame()
        viewport = (0, 0, 0, 400, 300)
        info = screen_grounding.frame_info(image, metadata, (10, 20), DISPLAY)
        info["viewport"] = viewport
        selection = {"status": "selected", "bounds": DISPLAY[1], "region": (30, 50, 200, 150),
                     "window": (10, 20), "crop": b"synthetic crop", "frame_info": info,
                     "valid": lambda: True}
        model = Mock(available=True, provider="ollama")
        model.vision.return_value = ('[[HELPIE_QUESTIONS]]' + json.dumps(
            {"complete": True, "candidates": [{"text": "2x+3=11", "box": [.1, .1, .8, .3]}]}))
        with ExitStack() as stack:
            for obj, name, value in (
                (brain, "LlmBrain", model), (brain.memory, "as_prompt", ""),
                (brain.actions, "selected_region_is_owned", True),
                (brain.actions, "selected_window_primary_display", DISPLAY),
                (brain.viewport_guard, "stamp", viewport),
                (shell, "live_capture_status", {"companion_active": True}),
            ):
                stack.enter_context(patch.object(obj, name, return_value=value))
            capture = stack.enter_context(patch.object(shell, "capture_primary_once"))
            agent = brain.Brain({"screen_context_consent": False, "companion_live_view_consent": True})
            agent.on_event = Mock()
            agent.handle("Solve this", source="companion", selection=selection)
            model.vision.assert_not_called()
            capture.assert_not_called()
            agent.cfg["screen_context_consent"] = True
            result = agent.handle("Solve this", source="companion", selection=selection)
            self.assertIn("x = 4", result)
            model.vision.assert_called_once()
            self.assertEqual(model.vision.call_args.args[1], b"synthetic crop")
            capture.assert_not_called()

    def test_multiple_questions_require_one_use_choice(self):
        candidates = [{"text": "x=1", "box": [.1, .1, .4, .2]},
                      {"text": "x=2", "box": [.1, .5, .4, .6]}]
        with self.selected_agent(candidates) as (agent, model, selection, capture):
            answer = agent.handle("Solve this", source="companion", selection=selection)
            self.assertIn("Choose one by number", answer)
            self.assertNotIn("x=1", answer)
            result = agent.handle("2", source="companion")
            self.assertIn("x = 2", result)
            self.assertIsNone(agent._focus_pending)
            model.vision.assert_called_once()
            capture.assert_not_called()
            marks = [c.args[0] for c in agent.on_event.call_args_list
                     if c.args[0]["type"] == "visual_annotations"]
            self.assertEqual(len(marks), 1)
            self.assertAlmostEqual(marks[0]["items"][0]["x1"], (30 + .1 * 170) / 400)

    def test_uncertain_and_changed_target_do_not_solve(self):
        for payload in (
            {"complete": False, "candidates": [{"text": "x=1", "box": [0, 0, 1, 1]}]},
            {"complete": True, "candidates": [{"text": "x=1", "box": [0, 0, 2, 1]}]},
            {"complete": True, "candidates": [{"text": "x=1", "box": [0, 0, 0, 1]}]},
        ):
            self.assertIsNone(read_candidates("[[HELPIE_QUESTIONS]]" + json.dumps(payload)))
        candidates = [{"text": "x=1", "box": [0, 0, .4, .2]},
                      {"text": "x=2", "box": [0, .5, .4, .7]}]
        with self.selected_agent(candidates) as (agent, model, selection, capture):
            agent.handle("Solve this", source="companion", selection=selection)
            with patch.object(brain.viewport_guard, "stamp", return_value="changed"):
                self.assertIn("changed", agent.handle("1", source="companion"))
            model.vision.assert_called_once()
            capture.assert_not_called()

    def test_server_choice_and_unrelated_local_turn(self):
        import server

        candidates = [{"text": "x=1", "box": [0, 0, .4, .2]},
                      {"text": "x=2", "box": [0, .5, .4, .7]}]
        with self.selected_agent(candidates) as (agent, model, selection, capture):
            app = server.App.__new__(server.App)
            app.brain, app.bus, app.history = agent, Mock(), Mock()
            app._visual_turn = threading.local()
            app._visual_annotations_lock = threading.Lock()
            app._visual_annotations = {"revision": 0, "items": []}
            app._paper_lock, app._voice_turn_guard = threading.Lock(), threading.Lock()
            app._paper_answers = {}
            app.push_state, app._schedule_explanation, app.present_card = Mock(), Mock(), Mock()
            agent.on_event.side_effect = lambda event: (
                app._on_brain_event(event) if event["type"] == "math_lesson" else None)
            app._reply_turn("Solve this", "companion", threading.Event(), selection)
            prompt = app.current_visual_annotations()
            self.assertIn("Choose one by number", prompt["selection_prompt"])
            self.assertEqual(prompt["turn_id"], app._speech_turn_id)
            result = app._reply_turn("2", "companion", threading.Event())
            self.assertIn("x = 2", result)
            self.assertTrue(app.present_card.called)
            self.assertNotIn("x=1", str(app.history.append.call_args_list))
            agent.handle("Solve this", source="companion", selection=selection)
            app._reply_turn("2+2", "chat", threading.Event())
            self.assertIsNone(agent._focus_pending)
            model.vision.assert_called()
            capture.assert_not_called()

    def test_server_rejects_delayed_selection_prompt(self):
        import server
        app = server.App.__new__(server.App)
        app._visual_annotations_lock = threading.Lock()
        app._visual_annotations = {"revision": 0, "items": []}
        old_turn = app._begin_speech_turn()
        new_turn = app._begin_speech_turn()
        app._set_selection_prompt("Choose an old question", old_turn, threading.Event())
        self.assertEqual(app.current_visual_annotations()["selection_prompt"], "")
        app._set_selection_prompt("Choose a new question", new_turn, threading.Event())
        self.assertEqual(app.current_visual_annotations()["selection_prompt"], "Choose a new question")
        app._begin_speech_turn()
        self.assertEqual(app.current_visual_annotations()["selection_prompt"], "")

    def test_late_or_revoked_reading_is_discarded(self):
        candidates = [{"text": "x=1", "box": [0, 0, .4, .2]}]
        for revoke in (False, True):
            with self.subTest(revoke=revoke), self.selected_agent(candidates) as (agent, model, selection, capture):
                response = model.vision.return_value

                def late_reading(*args, **kwargs):
                    if revoke:
                        agent.cfg["screen_context_consent"] = False
                    else:
                        agent.clear_focus_question()
                    return response

                model.vision.side_effect = late_reading
                answer = agent.handle("Solve this", source="companion", selection=selection)
                self.assertIn("cancelled" if revoke else "changed", answer)
                self.assertIsNone(agent._focus_pending)
                self.assertFalse(any(c.args[0]["type"] in {"math_lesson", "visual_annotations"}
                                     for c in agent.on_event.call_args_list))
                capture.assert_not_called()

    def test_choice_invalidated_during_viewport_check_never_publishes(self):
        candidates = [{"text": "x=1", "box": [0, 0, .4, .2]},
                      {"text": "x=2", "box": [0, .5, .4, .7]}]
        with self.selected_agent(candidates) as (agent, model, selection, capture):
            agent.handle("Solve this", source="companion", selection=selection)
            agent.on_event.reset_mock()

            checks = []

            def changed_during_check(window):
                checks.append(window)
                if len(checks) == 2:
                    agent.clear_focus_question()
                return selection["frame_info"]["viewport"]

            with patch.object(brain.viewport_guard, "stamp", side_effect=changed_during_check):
                result = agent.handle("2", source="companion")
            self.assertIn("cancelled", result)
            self.assertFalse(any(c.args[0]["type"] in {"math_lesson", "visual_annotations"}
                                 for c in agent.on_event.call_args_list))
            capture.assert_not_called()
