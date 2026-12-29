from __future__ import annotations

import copy
import json
import sys
import tempfile
import uuid
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "core"))
import note_scene
import server


class VisualSubjectTests(unittest.TestCase):
    def setUp(self):
        root = Path(__file__).resolve().parents[1] / ".codex-local" / ("subject-test-" + uuid.uuid4().hex)
        root.mkdir(parents=True)
        self.temp = tempfile.TemporaryDirectory(dir=root)
        self.addCleanup(root.rmdir)
        self.addCleanup(self.temp.cleanup)

    def test_visual_subject(self):
        self.assertIsNone(note_scene.checked_scene({"labels": [{"part": "missing"}]}, "atom"))
        scene = note_scene.shark_scene()
        bad = copy.deepcopy(scene)
        bad["primitives"][0]["position"][0] = float("nan")
        self.assertIsNone(note_scene.checked_scene(bad, "shark"))
        bad = copy.deepcopy(scene)
        bad["labels"][0]["part"] = "missing"
        self.assertIsNone(note_scene.checked_scene(bad, "shark"))
        self.assertIsNone(note_scene.checked_scene(scene, "atom"))
        self.assertIsNotNone(note_scene.checked_scene(scene, "shark"))

    def test_heart_apex_is_not_a_cone_conflict(self):
        scene = note_scene.shark_scene()
        scene["labels"] = [dict(scene["labels"][0], text="Heart apex")]
        self.assertIsNotNone(note_scene.checked_scene(scene, "heart"))
        scene["labels"].append(dict(scene["labels"][0], text="Cone"))
        self.assertIsNone(note_scene.checked_scene(scene, "heart"))

    def test_server_uses_subject_check_and_fallback(self):
        scene = note_scene.shark_scene()
        llm = Mock(available=True)
        reply = "Shark. [[HELPIE_SCENE]]" + json.dumps(scene)
        with patch.object(server, "_drawing_chat", return_value=reply):
            _, items = server.generate_paper_scene(llm, "Show a 3D atom")
        self.assertEqual(items[0]["kind"], "scene2d")


if __name__ == "__main__":
    unittest.main()
