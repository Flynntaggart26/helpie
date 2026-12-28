from __future__ import annotations

import unittest
from pathlib import Path
import sys
import copy
import json
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "core"))
import note_scene
import scene_budget
import server
import visual_notes


class Contract(unittest.TestCase):
    def test_scene_budget(self):
        self.assertTrue(scene_budget.fits(3, 2, 64))
        self.assertFalse(scene_budget.fits(10000, 2, 64))
        self.assertFalse(scene_budget.fits(2, -1, 64))
        self.assertTrue(scene_budget.fits(64, 16, 4096))
        for args in ((65, 1, 1), (1, 17, 1), (1, 1, 4097), (True, 1, 1)):
            self.assertFalse(scene_budget.fits(*args))

    def test_scene_budget_1(self):
        scene = note_scene.shark_scene()
        scene["labels"] = [scene["labels"][0]] * 17
        with self.assertRaises(ValueError):
            note_scene.validate_scene(scene)
        with self.assertRaises(ValueError):
            visual_notes.create_card("Oversized", "Test", [{"kind": "scene3d", "scene": scene}])
        scene = note_scene.shark_scene()
        part = scene["primitives"][0]
        scene["primitives"] = [dict(part, id=f"part{i}", position=[i / 2, 0, 0]) for i in range(16)]
        with self.assertRaises(ValueError):
            note_scene.validate_scene(scene)

    def test_scene_budget_2(self):
        scene = {"version": 1, "schematic": True,
                 "primitives": [{"id": "body", "kind": "ellipsoid", "position": [0, 0, 0],
                                 "scale": [1, 1, 1], "rotation": [0, 0, 0], "color": "#123456"}],
                 "labels": [{"text": "Body", "position": [0, 0, 0], "part": "body"}],
                 "camera": {"yaw": 0, "pitch": 0, "zoom": 1}}
        self.assertEqual(note_scene.validate_scene(scene)["labels"][0]["part"], "body")
        for mutate in (lambda s: s["labels"][0].update(part="missing"),
                       lambda s: s["labels"][0].update(position=[9, 9, 9]),
                       lambda s: s["primitives"].append(copy.deepcopy(s["primitives"][0])),
                       lambda s: s["primitives"][0].update(position=[float("nan"), 0, 0])):
            bad = copy.deepcopy(scene)
            mutate(bad)
            with self.assertRaises(ValueError):
                note_scene.validate_scene(bad)
        llm = Mock(available=True)
        with patch.object(server, "_drawing_chat", return_value="Bad [[HELPIE_SCENE]]" + json.dumps({"url": "https://example.invalid"})):
            self.assertEqual(server.generate_paper_scene(llm, "Show a 3D cell")[1], [])
        with patch.object(server, "_drawing_chat", return_value="A cell. [[HELPIE_SCENE]]" + json.dumps(scene)):
            _, items = server.generate_paper_scene(llm, "Show a 3D cell")
            self.assertTrue(items[0]["scene"]["schematic"])
            card = visual_notes.create_card("Cell", "Test", items)
            self.assertEqual(card["visual_items"], items)
        bad = copy.deepcopy(scene)
        bad["labels"][0]["part"] = "missing"
        with patch.object(server, "_drawing_chat", return_value="Bad [[HELPIE_SCENE]]" + json.dumps(bad)):
            self.assertEqual(server.generate_paper_scene(llm, "Show a 3D cell")[1], [])

    def test_topic_specific_fallbacks(self):
        llm = Mock(available=False)
        for subject in ("atom", "cone", "heart"):
            answer, items = server.generate_paper_scene(llm, "Show a 3D " + subject)
            self.assertIn("schematic", answer.lower())
            self.assertEqual(items[0]["kind"], "scene2d")
            self.assertEqual(note_scene.validate_diagram(items[0]["scene"]), items[0]["scene"])
        self.assertEqual(server.generate_paper_scene(llm, "Show a 3D galaxy")[1], [])

    def test_topic_prefers_valid_model_and_falls_back_safely(self):
        llm = Mock(available=True)
        scene = {"version": 1, "schematic": True,
                 "primitives": [{"id": "nucleus", "kind": "ellipsoid", "position": [0, 0, 0],
                                 "scale": [1, 1, 1], "rotation": [0, 0, 0], "color": "#123456"}],
                 "labels": [{"text": "Nucleus", "position": [0, 0, 0], "part": "nucleus"}],
                 "camera": {"yaw": 0, "pitch": 0, "zoom": 1}}
        with patch.object(server, "_drawing_chat", return_value="Atom. [[HELPIE_SCENE]]" + json.dumps(scene)) as chat:
            _, items = server.generate_paper_scene(llm, "Show a 3D atom")
            self.assertEqual(items[0]["kind"], "scene3d")
            chat.assert_called_once()
        scene["labels"][0]["text"] = "Shark fin"
        with patch.object(server, "_drawing_chat", return_value="Shark. [[HELPIE_SCENE]]" + json.dumps(scene)):
            _, items = server.generate_paper_scene(llm, "Show a 3D atom")
            self.assertEqual(items[0]["kind"], "scene2d")
        import threading
        cancel = threading.Event()
        def cancelled(*args):
            cancel.set()
            return None
        with patch.object(server, "_drawing_chat", side_effect=cancelled):
            self.assertEqual(server.generate_paper_scene(llm, "Show a 3D atom", cancel), ("", []))
