from __future__ import annotations

import sys
import threading
import tempfile
import copy
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "core"))
from geometry_steps import altitude
import geometry_steps
import note_scene
import server
import speech_sync
import visual_notes


class GeometryTests(unittest.TestCase):
    def test_geometry_steps(self):
        self.assertEqual(altitude((0, 0), (0, 4), (3, 2)), (0, 2))
        self.assertIsNone(altitude((1, 1), (1, 1), (3, 2)))

    def test_geometry_steps_1(self):
        self.assertEqual(altitude((0, 0), (0, 4), (3, 2)), (0, 2))

    def test_geometry_steps_2(self):
        self.assertIsNone(altitude((1, 1), (1, 1), (3, 2)))

    def test_projection_and_exterior_extension(self):
        self.assertEqual(altitude((0, 0), (2, 0), (3, 4)), (3, 0))
        self.assertIsNone(altitude((0, 0), (1, float("inf")), (2, 2)))
        scene = geometry_steps.triangle_diagram((0, 0), (2, 0), (3, 4))
        dashed = [s for s in scene["shapes"] if s.get("dashed")]
        self.assertEqual(len(dashed), 2)
        self.assertEqual(dashed[0]["points"][1], dashed[1]["points"][1])
        self.assertIsNone(geometry_steps.triangle_diagram((0, 0), (1, 0), (2, 0)))

    def test_right_triangle_area_and_strict_request(self):
        for request in ("Find the area of a right triangle with legs 3 and 4",
                        "Dik kenarları 3 ve 4 olan dik üçgenin alanını hesapla"):
            with self.subTest(request=request):
                answer, item = geometry_steps.solve_request(request)
                self.assertIn("= 6 square units", answer)
                scene = item["scene"]
                self.assertEqual({s["step"] for s in scene["shapes"]}, {0, 1})
                self.assertTrue(any(s.get("dashed") and s["step"] == 1 for s in scene["shapes"]))
                self.assertTrue(any(l["text"].startswith("Area = ") and l["step"] == 2
                                    for l in scene["labels"]))
                self.assertTrue(any(s["kind"] == "curve" for s in scene["shapes"]))
                self.assertEqual(note_scene.validate_diagram(scene), scene)
        for request in ("Find the area of a right triangle with legs 3 and 0",
                        "Find the area of a right triangle with legs 3 cm and 4 m",
                        "Find the area of a right triangle with legs 3 and 4 and open settings",
                        "Find the area of a triangle", "Draw a triangle on my screen"):
            self.assertIsNone(geometry_steps.solve_request(request))

    def test_legacy_steps_and_invalid_steps(self):
        scene = note_scene.water_cycle_diagram()
        self.assertTrue(all(x["step"] == 0 for x in scene["shapes"] + scene["labels"]))
        for value in (True, -1, 32, 1.5, "1"):
            bad = copy.deepcopy(scene)
            bad["shapes"][0]["step"] = value
            with self.assertRaises(ValueError):
                note_scene.validate_diagram(bad)

    def test_card_save_open_and_speech_steps(self):
        answer, item = geometry_steps.solve_request("Find the area of a right triangle with legs 3 and 4")
        with tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parents[1] / ".codex-local") as folder:
            with patch.object(visual_notes, "NOTES_FILE", Path(folder) / "notes.json"):
                card = visual_notes.create_card("Triangle", answer, [item])
                note = visual_notes.save_note("", "Triangle", [], card["visual_items"], answer)
                self.assertEqual(visual_notes.get_note(note["id"])["visual_items"], [item])
        plan = speech_sync.SpeechPresentation(server._geometry_segments(answer), [item])
        self.assertEqual(plan.snapshot()["scenes"][0]["step_count"], 0)
        for index in range(3):
            plan.advance(index)
            self.assertEqual(plan.snapshot()["scenes"][0]["step_count"], index + 1)
        plan.finish()
        self.assertEqual(plan.snapshot()["scenes"][0]["step_count"], 3)

    def test_real_typed_request_route_is_local(self):
        app = server.App.__new__(server.App)
        app._visual_turn = threading.local()
        app._paper_lock = threading.Lock()
        app._paper_answers = {}
        app._voice_turn_guard = threading.Lock()
        app.brain, app.bus, app.history, app.speaker = Mock(), Mock(), Mock(), Mock()
        app._schedule_explanation = Mock()
        app.present_card = Mock(return_value=True)
        answer = app._reply_turn("Find the area of a right triangle with legs 3 and 4", "companion", threading.Event())
        self.assertIn("= 6 square units", answer)
        self.assertEqual(app.present_card.call_args.args[2][0]["kind"], "scene2d")
        self.assertIsNotNone(app._visual_turn.speech_plan)
        app.brain.handle.assert_not_called()

    def test_runtime_assets_include_geometry_and_dependencies(self):
        from build_exe import CORE_RUNTIME_FILES
        for name in ("geometry_steps.py", "math_teaching.py", "focus_question.py", "focus_target.py",
                     "viewport_guard.py", "ptt_shortcut.py"):
            self.assertIn(name, CORE_RUNTIME_FILES)
