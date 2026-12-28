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


class DynamicDrawingTests(unittest.TestCase):
    def test_explicit_bilingual_routing(self):
        cases = {
            "Draw a diagram of the water cycle": "2d",
            "Could you draw a labeled diagram of a neuron?": "2d",
            "Draw a 3D model of a heart": "3d",
            "Show me a 3D shark": "3d",
            "Su döngüsünün diyagramını çiz": "2d",
            "Bir nöron şeması çiz": "2d",
            "Kalbin 3 boyutlu modelini göster": "3d",
            "Köpekbalığını 3 boyutlu göster": "3d",
            "Don't draw a diagram of a heart": None,
            "Please do not draw a 3D shark": None,
            "I like to draw diagrams": None,
            "Can you explain why people draw 3D models?": None,
            "Draw a conclusion": None,
            "Draw a bath": None,
            "Show a 3D shark": "3d",
            "Bir kalp çizelgesi çizebilir misin?": "2d",
            "I want you to draw a neuron": "2d",
            "Draw a 2D diagram of a 3D printer": "2d",
            "Draw a diagram of a 3D printer": "2d",
            "Draw a 3D printer": "2d",
            "Draw a distinction between X and Y": None,
            "Draw a parallel between X and Y": None,
            "Draw parallels between X and Y": None,
            "Draw a diagram of a climate model": "2d",
            "Draw a climate model diagram": "2d",
            "İklim modelinin şemasını çiz": "2d",
            "3B modelinin şemasını çiz": "2d",
            "Kalbin modelini çiz": "3d",
            "Kalbin 3B modelini göster": "3d",
            "Kalbin 2B şemasını çiz": "2d",
            "3D kalp modeli oluştur": "3d",
            "Draw a diagram of a heart in 3D": "3d",
            "Draw a diagram of a heart as 3D": "3d",
            "Draw me a conclusion": None,
            "Draw me a bath": None,
            "Draw a diagram of a computer screen": "2d",
            "Draw a display circuit": "2d",
            "Draw a diagram on my screen": None,
            "Draw a diagram of the selected text": None,
            "Draw a diagram from https://example.invalid": "invalid",
            "Draw a diagram from C:\\private\\notes.txt": "invalid",
            "Plot y=x from https://example.invalid": "invalid",
            "Plot y=x from C:\\private\\notes.txt": "invalid",
            "Draw a graph from https://example.invalid": "invalid",
            "Kalp şeması çizme": None,
            "Ekrandaki şemayı çiz": None,
            "Draw a diagram of the selected text": None,
            "Draw a graph of x squared": None,
        }
        for request, expected in cases.items():
            with self.subTest(request=request):
                self.assertEqual(server.drawing_mode(request), expected)
        for request in ("I want you to draw a graph of x squared", "Su grafiğini çizer misin?"):
            self.assertTrue(server.standalone_graph_request(request))
            self.assertIsNone(server.drawing_mode(request))
        for request in ("Grafik çizme", "Draw a graph of selected text", "Do not draw a graph"):
            self.assertFalse(server.standalone_graph_request(request))

    def test_diagram_protocol_validation(self):
        diagram = note_scene.water_cycle_diagram()
        self.assertEqual(note_scene.validate_diagram(diagram), diagram)
        for mutation in (
            lambda d: d.update(url="https://example.invalid"),
            lambda d: d["shapes"][0].update(kind="script"),
            lambda d: d["shapes"][0].update(x=float("nan")),
            lambda d: d["shapes"][0].update(x=True),
            lambda d: d["labels"][0].update(text="file:///private"),
            lambda d: d["shapes"].extend([d["shapes"][0]] * 100),
        ):
            bad = copy.deepcopy(diagram)
            mutation(bad)
            with self.assertRaises(ValueError):
                note_scene.validate_diagram(bad)
        item = {"kind": "scene2d", "scene": diagram}
        self.assertEqual(visual_notes.create_card("Water", "Cycle", [item])["visual_items"], [item])

    def test_new_primitives_validate(self):
        scene = note_scene.shark_scene()
        for kind in ("cylinder", "torus", "pyramid"):
            scene["primitives"][0]["kind"] = kind
            self.assertEqual(note_scene.validate_scene(scene)["primitives"][0]["kind"], kind)

    def test_isolated_model_and_cancel(self):
        provider = Mock()
        provider.available = True
        provider.history = ["private"]
        provider.memory_text = "private"
        diagram = note_scene.water_cycle_diagram()
        provider.chat.return_value = "Water cycle. [[HELPIE_DIAGRAM]]" + json.dumps(diagram)
        answer, items = server.generate_paper_diagram(provider, "Draw a diagram of a neuron")
        self.assertEqual(answer, "Water cycle.")
        self.assertEqual(items[0]["kind"], "scene2d")
        self.assertEqual(provider.history, ["private"])
        self.assertEqual(provider.memory_text, "private")
        cancel = threading.Event()
        cancel.set()
        provider.chat.reset_mock()
        self.assertEqual(server.generate_paper_diagram(provider, "Draw a neuron", cancel)[1], [])
        provider.chat.assert_not_called()
        provider.chat.return_value = 'Bad [[HELPIE_DIAGRAM]]{"url":"file:///secret"}'
        self.assertEqual(server.generate_paper_diagram(provider, "Draw a neuron")[1], [])

    def test_chat_and_companion_open_cards_without_screen(self):
        app = server.App.__new__(server.App)
        app._visual_turn = threading.local()
        app._paper_lock = threading.Lock()
        app._paper_answers = {}
        app._voice_turn_guard = threading.Lock()
        app.brain, app.bus, app.history, app.speaker = Mock(), Mock(), Mock(), Mock()
        app.brain.llm.available = True
        app.brain.llm.chat.return_value = "Water cycle. [[HELPIE_DIAGRAM]]" + json.dumps(
            note_scene.water_cycle_diagram())
        app._schedule_explanation = Mock()
        app.present_card = Mock(return_value=True)
        for source in ("chat", "companion"):
            answer = app._reply_turn("Draw a diagram of the water cycle", source, threading.Event())
            self.assertEqual(answer, "Water cycle.")
            self.assertEqual(app.present_card.call_args.args[2][0]["kind"], "scene2d")
        app.brain.handle.assert_not_called()

    def test_graph_dimension_and_source_routes(self):
        app = server.App.__new__(server.App)
        app._visual_turn = threading.local()
        app._paper_lock = threading.Lock()
        app._paper_answers = {}
        app._voice_turn_guard = threading.Lock()
        app.brain, app.bus, app.history, app.speaker = Mock(), Mock(), Mock(), Mock()
        app.brain.llm.available = True
        app.brain.llm.chat.return_value = ('Graph. [[HELPIE_VISUAL]]{"version":1,"items":['
            '{"kind":"graph","x":0.1,"y":0.1,"width":0.8,"height":0.8,"expression":"x^2"}]}')
        app._schedule_explanation = Mock()
        app.present_card = Mock(return_value=True)
        for source in ("chat", "companion"):
            for request in ("Draw a graph of x squared", "Grafiğini çiz"):
                with self.subTest(source=source, request=request):
                    self.assertEqual(app._reply_turn(request, source, threading.Event()), "Graph.")
                    self.assertEqual(app.present_card.call_args.args[2][0]["kind"], "graph")
            for request in ("Draw a 3D graph of z=x+y", "Plot a three-dimensional graph",
                            "3 boyutlu grafik çiz", "Draw a graph in 3D",
                            "Draw a graph of z=x+y in 3D"):
                with self.subTest(source=source, request=request):
                    app.brain.llm.chat.reset_mock()
                    app.present_card.reset_mock()
                    answer = app._reply_turn(request, source, threading.Event())
                    self.assertIn("3D graph", answer)
                    app.brain.llm.chat.assert_not_called()
                    app.present_card.assert_not_called()
            for request in ("Plot y=x from https://example.invalid", "Plot y=x from C:\\private\\notes.txt"):
                with self.subTest(source=source, request=request):
                    app.brain.llm.chat.reset_mock()
                    app.present_card.reset_mock()
                    self.assertIn("without including", app._reply_turn(request, source, threading.Event()))
                    app.brain.llm.chat.assert_not_called()
                    app.present_card.assert_not_called()
        app.brain.handle.assert_not_called()

    def test_cancel_running_provider_discards_late_result(self):
        entered, release, cancelled = threading.Event(), threading.Event(), threading.Event()
        provider = Mock()
        provider.available = True
        def blocked(_prompt):
            entered.set()
            release.wait(3)
            return "Late. [[HELPIE_DIAGRAM]]" + json.dumps(note_scene.water_cycle_diagram())
        provider.chat.side_effect = blocked
        results = []
        worker = threading.Thread(target=lambda: results.append(
            server.generate_paper_diagram(provider, "Draw a cycle", cancelled)))
        try:
            worker.start()
            self.assertTrue(entered.wait(2))
            cancelled.set()
            worker.join(1)
            self.assertFalse(worker.is_alive())
            self.assertEqual(results[0][1], [])
        finally:
            release.set()
            worker.join(2)

    def test_diagram_save_reopen_and_packaging(self):
        item = {"kind": "scene2d", "scene": note_scene.water_cycle_diagram()}
        with tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parents[1] / ".codex-local") as folder:
            with patch.object(visual_notes, "NOTES_FILE", Path(folder) / "notes.json"):
                saved = visual_notes.save_note("", "Water", [], [item], "Cycle")
                self.assertEqual(visual_notes.get_note(saved["id"])["visual_items"], [item])
        from build_exe import UI_RUNTIME_FILES
        from build_sidecar import DATA_FILES
        self.assertIn("note-2d.js", UI_RUNTIME_FILES)
        self.assertIn(("ui/note-2d.js", "ui"), DATA_FILES)


if __name__ == "__main__":
    unittest.main()
