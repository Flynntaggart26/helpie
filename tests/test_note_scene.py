from __future__ import annotations

import copy
import json
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "core"))
import note_scene
import server
import visual_notes


class SceneTests(unittest.TestCase):
    def test_limits_and_untrusted_data(self):
        scene = note_scene.shark_scene()
        self.assertEqual(note_scene.validate_scene(scene), scene)
        mutations = [
            lambda s: s.update(url="https://example.invalid"),
            lambda s: s["primitives"].extend([s["primitives"][0]] * 65),
            lambda s: s["labels"].extend([s["labels"][0]] * 129),
            lambda s: s["primitives"][0].update(kind="script"),
            lambda s: s["primitives"][0].update(position=[float("nan"), 0, 0]),
            lambda s: s["primitives"][0].update(scale=[True, 1, 1]),
            lambda s: s["camera"].update(zoom=float("inf")),
            lambda s: s["labels"][0].update(text="x" * 257),
            lambda s: s["labels"][0].update(text="x" * (note_scene.MAX_SCENE_BYTES + 1)),
            lambda s: s["labels"][0].update(text="file:///example"),
            lambda s: s["labels"][0].update(text="\u202eSpoof"),
        ]
        for mutate in mutations:
            with self.subTest(mutate=mutate):
                bad = copy.deepcopy(scene)
                mutate(bad)
                with self.assertRaises(ValueError):
                    note_scene.validate_scene(bad)

    def test_typed_companion_opens_card_without_screen_or_provider(self):
        app = server.App.__new__(server.App)
        app._visual_turn = threading.local()
        app._paper_lock = threading.Lock()
        app._paper_answers = {}
        app._voice_turn_guard = threading.Lock()
        app.brain = Mock()
        app.brain.llm.available = False
        app.bus, app.history, app.speaker = Mock(), Mock(), Mock()
        app._schedule_explanation = Mock()
        app.present_card = Mock(return_value=True)
        for request in ("Show me a 3D shark", "Köpekbalığını 3 boyutlu göster"):
            self.assertTrue(server.standalone_scene_request(request))
            answer = app._reply_turn(request, "companion", threading.Event())
            self.assertIn("shark", answer)
            item = app.present_card.call_args.args[2][0]
            self.assertEqual(item["kind"], "scene3d")
            self.assertEqual(len(item["scene"]["labels"]), 5)
        app.brain.handle.assert_not_called()
        app.brain.llm.chat.assert_not_called()
        self.assertFalse(server.standalone_scene_request("Show a 3D shark on my screen"))

    def test_generated_scene_and_graph_do_not_pollute_history(self):
        class Provider:
            available = True
            memory_text = "private"
            def __init__(self, reply):
                self.history = ["old"]
                self.reply = reply
            def chat(self, prompt):
                self.history.extend([prompt, self.reply])
                return self.reply
        scene = note_scene.shark_scene()
        provider = Provider("A model. [[HELPIE_SCENE]]" + json.dumps(scene))
        answer, items = server.generate_paper_scene(provider, "Show a 3D cell")
        self.assertEqual(answer, "A model.")
        self.assertEqual(items[0]["kind"], "scene3d")
        self.assertEqual(provider.history, ["old"])
        provider.reply = ('A graph. [[HELPIE_VISUAL]]{"version":1,"items":['
                          '{"kind":"graph","x":0.1,"y":0.1,"width":0.8,"height":0.8,"expression":"x^2"}]}')
        self.assertEqual(server.generate_paper_graph(provider, "Draw a graph")[0], "A graph.")
        self.assertEqual(provider.history, ["old"])
        provider.reply = 'Bad [[HELPIE_SCENE]]{"url":"https://example.invalid"}'
        self.assertEqual(server.generate_paper_scene(provider, "Show a 3D cell")[1], [])

    def test_scene_card_and_notebook_round_trip(self):
        scene = {"kind": "scene3d", "scene": note_scene.shark_scene()}
        with tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parents[1] / ".codex-local") as folder:
            with patch.object(visual_notes, "NOTES_FILE", Path(folder) / "notes.json"):
                card = visual_notes.create_card("Shark", "Anatomy", [scene])
                note = visual_notes.save_note("", "Shark", [], card["visual_items"], "Anatomy")
                self.assertEqual(visual_notes.get_note(note["id"])["visual_items"], [scene])
                bad = copy.deepcopy(scene)
                bad["scene"]["primitives"][0]["kind"] = "url"
                with self.assertRaises(ValueError):
                    visual_notes.create_card("Bad", "Bad", [bad])

    def test_runtime_packaging_includes_renderer_and_validator(self):
        from build_exe import CORE_RUNTIME_FILES, UI_RUNTIME_FILES
        from build_sidecar import DATA_FILES
        self.assertIn("note_scene.py", CORE_RUNTIME_FILES)
        self.assertIn("note-3d.js", UI_RUNTIME_FILES)
        self.assertIn(("core/note_scene.py", "core"), DATA_FILES)
        self.assertIn(("ui/note-3d.js", "ui"), DATA_FILES)


if __name__ == "__main__":
    unittest.main()
