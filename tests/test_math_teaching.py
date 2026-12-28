from __future__ import annotations

import sys
import threading
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "core"))
import math_teaching


class MathTeachingTests(unittest.TestCase):
    def test_exact_and_equations(self):
        for text, answer in [
            ("1/3 + 1/6", "1/2"),
            ("Solve 2x + 3 = 11", "x = 4"),
            ("3x + 2 = x - 4 denklemini çöz", "x = -3"),
            ("x² - 5x + 6 = 0", "x = 2, 3"),
            ("0.1 + 0.2", "3/10"),
            ("1,5 + 2,5", "4"),
            ("5*0", "0"),
            ("-(2+3)", "-5"),
            ("2^2 + 1", "5"),
            ("Solve for x: 2x = 8.", "x = 4"),
            ("(x+1)/2 = 3", "x = 5"),
        ]:
            with self.subTest(text=text):
                lesson = math_teaching.solve_request(text)
                self.assertEqual(lesson["answer"], answer)
                self.assertTrue(lesson["steps"])
                self.assertTrue(lesson["check"])
                self.assertEqual(math_teaching.validate_lesson(lesson), lesson)

    def test_degenerate(self):
        self.assertEqual(math_teaching.solve_request("x=x")["answer"], "All real numbers")
        self.assertEqual(math_teaching.solve_request("x=x+1")["answer"], "No solution")
        self.assertEqual(math_teaching.solve_request("x²+1=0")["answer"], "No real solutions")
        self.assertEqual(math_teaching.solve_request("2+2=4")["answer"], "True")
        self.assertEqual(math_teaching.solve_request("2+2=5")["answer"], "False")

    def test_graphs_do_not_hide_roots(self):
        self.assertIsNotNone(math_teaching.graph_expression(math_teaching.solve_request("x²-5x+6=0")))
        self.assertIsNone(math_teaching.graph_expression(math_teaching.solve_request("x²-100=0")))
        self.assertIsNone(math_teaching.graph_expression(math_teaching.solve_request("x²+1=0")))

    def test_rejects_partial_and_unsafe(self):
        for text in ["solve 2x=4 and open settings", "what is x in history?",
                     "draw graph of x^2", "2+2; 3+3", "__import__('os')",
                     "x/0=1", "x^999999=2", "x*x*x=1", "1/(x+1)=2",
                     "1e999999", "0^0", "0^0=1", "1,2,3+4", "1.2.3+4", "2 3+4", "9" * 500,
                     "("*100 + "1" + ")"*100]:
            with self.subTest(text=text):
                self.assertIsNone(math_teaching.solve_request(text))

    def test_tampering_rejected(self):
        lesson = math_teaching.solve_request("x=2")
        lesson["answer"] = "x = 99"
        self.assertIsNone(math_teaching.validate_lesson(lesson))

    def test_screen_transcription_requires_one_complete_expression(self):
        text, lesson = math_teaching.screen_transcription(
            "Answer.\n[[HELPIE_MATH]]1,5+2,5\n[[HELPIE_VISUAL]]{}")
        self.assertEqual(lesson["answer"], "4")
        self.assertIn("[[HELPIE_VISUAL]]", text)
        for line in ("[[HELPIE_MATH]]x=2\n[[HELPIE_MATH]]x=3",
                     "[[HELPIE_MATH]]x=2 and x=3", "[[HELPIE_MATH]]x=2; 3"):
            self.assertIsNone(math_teaching.screen_transcription("Answer.\n" + line)[1])

    def test_spelled_screen_math_detection_preserves_nonmath(self):
        import brain
        for answer in ("The answer is four.", "The answer is twelve.", "The result is twenty-five.",
                       "Cevap dört.", "Sonuç yüz yirmi.", "x equals pi."):
            with self.subTest(answer=answer):
                self.assertTrue(brain._numeric_screen_answer(answer))
        for answer in ("The answer is photosynthesis.", "The answer is on the screen.", "Cevap fotosentez.",
                       "Which equation do you mean?"):
            with self.subTest(answer=answer):
                self.assertFalse(brain._numeric_screen_answer(answer))

    def test_entry_paths_card_storage_and_speech(self):
        import server
        import speech_sync
        import visual_notes

        app = server.App.__new__(server.App)
        app._visual_turn = threading.local()
        app._paper_lock = threading.Lock()
        app._paper_answers = {}
        app._voice_turn_guard = threading.Lock()
        app.brain, app.bus, app.history = Mock(), Mock(), Mock()
        app.push_state, app._schedule_explanation = Mock(), Mock()
        app.present_card = Mock(return_value=True)
        for source in ("chat", "companion"):
            self.assertIn("x = 2, 3", app._reply_turn("x²-5x+6=0", source, threading.Event()))
            items = app.present_card.call_args.args[2]
            self.assertEqual([i["kind"] for i in items], ["math_lesson", "graph"])
            self.assertEqual(visual_notes._normalize_visual_items(items), items)
            plan = app._schedule_explanation.call_args.args[3]
            self.assertEqual(plan.snapshot()["scenes"][0]["step_count"], 0)
            plan.advance(0)
            self.assertEqual(plan.snapshot()["scenes"][0]["step_count"], 1)
            plan.cancel()
            self.assertEqual(plan.snapshot()["scenes"][0]["step_count"], 1)
        app.brain.handle.assert_not_called()
        self.assertIn("one complete", app._reply_turn("Solve 2x=4 and open settings", "chat", threading.Event()))
        self.assertIn("one complete", app._reply_turn("x=2 and x=3", "companion", threading.Event()))
        app.brain.handle.assert_not_called()
        app.brain.handle.return_value = "Normal chat."
        self.assertEqual(app._reply_turn("What is the history of algebra?", "chat", threading.Event()), "Normal chat.")
        app.brain.handle.assert_called_once()
        for source in ("chat", "companion"):
            app.brain.handle.reset_mock()
            app.brain.handle.return_value = "Screen response."
            self.assertEqual(app._reply_turn("Solve 2x+3=11 on my screen", source, threading.Event()),
                             "Screen response.")
            self.assertTrue(app.brain.handle.call_args.kwargs["allow_screen_capture"])
            self.assertEqual(app.brain.handle.call_args.kwargs["source"], source)
        lesson = math_teaching.solve_request("2+2")
        plan = speech_sync.SpeechPresentation(server._math_segments(lesson), [lesson])
        plan.finish()
        self.assertEqual(plan.snapshot()["scenes"][0]["step_count"], len(lesson["steps"]) + 2)

    def test_screen_uses_one_existing_turn_and_preserves_marks(self):
        import brain
        import shell
        from screen_fixtures import DISPLAY, screen_frame

        model = Mock(available=True, provider="ollama")
        model.vision.return_value = (
            'The answer is x = 99.\n[[HELPIE_MATH]]2x+3=11\n'
            '[[HELPIE_VISUAL]]{"version":1,"items":['
            '{"kind":"underline","x1":0.1,"y1":0.3,"x2":0.5,"y2":0.3},'
            '{"kind":"equation","x":0.3,"y":0.35,"text":"x = 99"}]}')
        with patch.object(brain, "LlmBrain", return_value=model), \
             patch.object(brain.memory, "as_prompt", return_value=""), \
             patch.object(brain.viewport_guard, "stamp", return_value=(0, 0, 0, 400, 300)), \
             patch.object(brain.actions, "foreground_window_identity", return_value=(10, 20)), \
             patch.object(brain.actions, "foreground_primary_display", return_value=DISPLAY), \
             patch.object(shell, "live_capture_status", return_value={"companion_active": True}), \
             patch.object(shell, "capture_primary_once", return_value=screen_frame()) as capture:
            agent = brain.Brain({"screen_context_consent": True, "companion_live_view_consent": True})
            agent.on_event = Mock()
            result = agent.handle("Solve the question on my screen", source="companion")
            self.assertIn("x = 4", result)
            model.vision.assert_called_once()
            capture.assert_called_once()
            events = [call.args[0] for call in agent.on_event.call_args_list]
            marks = next(e["items"] for e in events if e["type"] == "visual_annotations")
            self.assertEqual(marks[0]["kind"], "underline")
            self.assertEqual(marks[1]["text"], "x = 4")
            self.assertTrue(any(e["type"] == "math_lesson" for e in events))
            agent.on_event.reset_mock()
            model.vision.return_value = "x = 99.\n[[HELPIE_MATH]]x^3=4"
            self.assertIn("could not verify", agent.handle("Solve the question on my screen", source="companion"))
            self.assertFalse(any(c.args[0]["type"] == "math_lesson" for c in agent.on_event.call_args_list))
            model.vision.return_value = "x = 99.\n[[HELPIE_MATH]]x=4"
            self.assertIn("x = 4", agent.handle("Solve the question on my screen", source="companion"))
            with patch.object(brain.actions, "capture_screen_context", return_value=screen_frame()):
                model.vision.return_value = "The answer is four."
                for source in ("chat", "companion"):
                    result = agent.handle("Solve 2x+3=11 on my screen", source=source)
                    self.assertIn("could not be verified locally", result)
                for answer in ("The answer is four.", "Cevap dört.", "x equals pi."):
                    model.vision.return_value = answer
                    for source in ("chat", "companion"):
                        result = agent.handle("Solve the question on my screen", source=source)
                        self.assertIn("could not be verified locally", result)
                for answer in ("The answer is photosynthesis.", "Cevap fotosentez.",
                               "Which equation do you mean?"):
                    model.vision.return_value = answer
                    for source in ("chat", "companion"):
                        result = agent.handle("Solve the question on my screen", source=source)
                        self.assertNotIn("could not be verified locally", result)
