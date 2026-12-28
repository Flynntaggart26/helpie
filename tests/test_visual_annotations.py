from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "core"))

from brain import SCREEN_REQUEST_RE, VISUAL_REQUEST_RE, _parse_visual_response  # noqa: E402
from visual_notes import _normalize_visual_items  # noqa: E402


class VisualAnnotationTests(unittest.TestCase):
    def test_late_and_repeated_explanation_spans(self):
        import server
        answer = "Repeated phrase. " + " ".join(f"Step {i}." for i in range(12))
        answer += " Repeated phrase. The right slope is -3."
        links = [("Repeated phrase.", 0), ("The right slope is -3.", 1), ("Step 9.", 2)]
        segments = server._explanation_segments(answer, links)
        self.assertGreater(len(segments), 8)
        self.assertEqual([piece for piece, indices, _ in segments if 1 in indices],
                         ["The right slope is -3."])
        self.assertEqual([piece for piece, indices, _ in segments if 2 in indices], ["Step 9."])
        self.assertFalse(any(0 in indices for _, indices, _ in segments))
        self.assertLessEqual(sum(delay for _, _, delay in segments), 10.0001)

    def test_reported_ambiguity_suppresses_even_well_formed_marks(self):
        mark = {"kind": "underline", "x1": .1, "y1": .3, "x2": .5, "y2": .3}
        for answer, extra in (("Which equation do you mean?", {}),
                              ("There are two identical equations. Which one do you mean?", {}),
                              ("Please choose a target.", {"ambiguous": True}),
                              ("Hangisini istiyorsun?", {})):
            with self.subTest(answer=answer):
                payload = dict(version=1, items=[mark], **extra)
                spoken, items = _parse_visual_response(answer + " [[HELPIE_VISUAL]]" + json.dumps(payload))
                self.assertEqual(spoken, answer)
                self.assertEqual(items, [])
        answer, items = _parse_visual_response("The slope is -3. [[HELPIE_VISUAL]]" +
            json.dumps({"version": 1, "items": [mark], "ambiguous": False}))
        self.assertEqual(len(items), 1)

    def test_explanation_segments_link_marks_and_cancel_late_events(self):
        import threading
        from unittest.mock import Mock
        import server
        import speech_sync

        answer = "The first line rises. The right slope is -3. Done."
        links = [("The first line rises.", 0), ("The right slope is -3.", 1)]
        self.assertEqual([indices for _, indices, _ in server._explanation_segments(answer, links)],
                         [[0], [1], []])
        app = server.App.__new__(server.App)
        app._visual_annotations_lock = threading.Lock()
        app._visual_annotations = {"items": [{}, {}], "revision": 0,
                                   "expires_at": float("inf")}
        app._visual_turn = threading.local()
        app._visual_turn.annotation_state = app._visual_annotations
        app.speaker = Mock()
        app.bus = Mock()
        cancel = threading.Event()
        plan = speech_sync.SpeechPresentation(server._explanation_segments(answer, links), [], cancel)
        app._schedule_explanation(answer, links, cancel, plan)
        _, advance, finish = app.speaker.say_segments.call_args.args
        self.assertEqual(app._visual_annotations["visible_indices"], [])
        advance(0)
        advance(1)
        cancel.set()
        advance(2)
        finish(2, True)
        events = [call.args[0] for call in app.bus.push.call_args_list]
        self.assertEqual([e["active_index"] for e in events], [0, 1])
        self.assertEqual(app._visual_annotations["visible_indices"], [0, 1])

    def test_image_rate_limit_is_reported_without_resending_frame(self) -> None:
        from unittest.mock import patch
        from llm import Brain, VisionRequestError

        model = Brain(provider="openai")
        model.openai_url = "http://localhost:1234/v1"
        with patch("llm.requests.post") as post:
            post.return_value.status_code = 429
            with self.assertRaisesRegex(VisionRequestError, "request limit"):
                model.vision("Solve the question", b"fixture", annotate=True)
        post.assert_called_once()
        parts = post.call_args.kwargs["json"]["messages"][-1]["content"]
        self.assertEqual(parts[-1]["type"], "image_url")

    def test_line_predicted_through_text_moves_below_ink(self) -> None:
        from io import BytesIO
        from PIL import Image, ImageDraw
        from brain import _align_equation_underline
        frame = Image.new("RGB", (200, 200), "white")
        draw = ImageDraw.Draw(frame)
        for x in range(20, 115, 10):
            draw.rectangle((x, 78, x + 4, 86), fill="black")
        encoded = BytesIO()
        frame.save(encoded, format="PNG")
        line = {"kind": "underline", "x1": .1, "x2": .6, "y1": .41, "y2": .41}
        _align_equation_underline(encoded.getvalue(), [line, {"kind": "equation"}])
        self.assertEqual((line["y1"], line["y2"]), (89 / 200, 89 / 200))

    def test_ollama_solution_keeps_spoken_text_and_validated_marks_separate(self) -> None:
        from llm import Brain
        from unittest.mock import patch
        model = Brain(provider="ollama")
        result = {"answer": "Four.", "equation": {"x": 500, "y": 600, "text": "x = 4"},
                  "underline": {"x1": -1, "x2": 700, "y1": 400, "y2": 400}}
        with patch.object(model, "_ollama_post", return_value=json.dumps(result)) as post:
            reply = model.vision("Solve this", b"fixture", annotate=True, equation_layout=True)
        self.assertTrue(post.call_args.kwargs["json_output"])
        answer, items = _parse_visual_response(reply)
        self.assertEqual(answer, "Four.")
        self.assertEqual([i["kind"] for i in items], ["equation"])
        self.assertEqual(items[0]["x"], 0.5)

    def test_explanation_must_match_the_spoken_answer(self) -> None:
        payload = {"version": 1, "items": [
            {"kind": "pin", "x": 0.2, "y": 0.3, "explanation": "The first point is here."},
            {"kind": "pin", "x": 0.4, "y": 0.5, "explanation": "Invented phrase"},
        ]}
        answer, items = _parse_visual_response(
            "The first point is here. [[HELPIE_VISUAL]]" + json.dumps(payload)
        )
        self.assertEqual(answer, "The first point is here.")
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]["explanation"], "The first point is here.")

    def test_accepts_only_bounded_pin_callout_and_arrow(self) -> None:
        payload = {
            "version": 1,
            "items": [
                {"kind": "pin", "x": 0.25, "y": 0.5, "label": "OK\nbutton"},
                {"kind": "callout", "x": 0.6, "y": 0.5, "number": 2,
                 "label": "second item"},
                {"kind": "arrow", "x1": 0.2, "y1": 0.2,
                 "x2": 0.9, "y2": 0.8, "label": ""},
            ],
        }
        text, items = _parse_visual_response(
            "The button is near the center. [[HELPIE_VISUAL]]" + json.dumps(payload)
        )

        self.assertEqual(text, "The button is near the center.")
        self.assertEqual([item["kind"] for item in items],
                         ["pin", "callout", "arrow"])
        self.assertEqual(items[0]["label"], "OKbutton")
        self.assertEqual(items[1]["number"], 2)

    def test_rejects_out_of_bounds_and_non_finite_coordinates(self) -> None:
        payload = {"version": 1, "items": [
            {"kind": "pin", "x": 1.1, "y": 0.5},
            {"kind": "rect", "x": 0.9, "y": 0.5, "width": 0.2, "height": 0.2},
            {"kind": "arrow", "x1": 0.1, "y1": float("nan"), "x2": 0.8, "y2": 0.8},
        ]}
        text, items = _parse_visual_response(
            "Here is the answer. [[HELPIE_VISUAL]]" + json.dumps(payload)
        )

        self.assertEqual(text, "Here is the answer.")
        self.assertEqual(items, [])

    def test_invalid_or_executable_payload_never_reaches_renderer(self) -> None:
        for payload in (
            "not-json",
            '{"version":1,"items":[{"kind":"pin","x":0.5,"y":0.5,"html":"<script>"}]}',
            '{"version":1,"items":[{"kind":"pin","x":0.5,"y":0.5}]} trailing text',
            '{"items":[{"kind":"pin","x":0.5,"y":0.5}]}',
            '{"version":2,"items":[{"kind":"pin","x":0.5,"y":0.5}]}',
            '{"version":true,"items":[{"kind":"pin","x":0.5,"y":0.5}]}',
        ):
            with self.subTest(payload=payload):
                text, items = _parse_visual_response(
                    "Answer. [[HELPIE_VISUAL]]" + payload
                )
                self.assertEqual(text, "Answer.")
                self.assertEqual(items, [])

    def test_screen_and_visual_requests_are_detected_in_english_and_turkish(self) -> None:
        for request in ("What do you see on my screen?", "Highlight the red button on my screen",
                        "Ekranımda ne görüyorsun?", "Ekrandaki şu butonu işaretle"):
            with self.subTest(request=request):
                self.assertRegex(request, SCREEN_REQUEST_RE)
        for request in ("circle the error",):
            with self.subTest(request=request):
                self.assertNotRegex(request, SCREEN_REQUEST_RE)
        for request in ("Highlight the red button", "Şu butonu işaretle"):
            with self.subTest(request=request):
                self.assertRegex(request, VISUAL_REQUEST_RE)
        self.assertRegex("circle the chart legend", VISUAL_REQUEST_RE)
        for request in ("Ekranıma merhaba yazar mısın?", "Merhaba yaz ekrana",
                        "Ekranda sonucu yaz", "Write hello on this screen"):
            with self.subTest(request=request):
                self.assertRegex(request, VISUAL_REQUEST_RE)
        self.assertNotRegex("not defterine merhaba yaz", VISUAL_REQUEST_RE)

    def test_screen_questions_and_solutions_require_screen_reference(self) -> None:
        for request in ("ekrandaki soruyu çöz", "ekranımdaki matematik sorusunu çöz",
                        "ekrandaki soruyu coz", "solve the question on my screen",
                        "ekranımda ne var", "ekranımda neler var",
                        "whats on my screen", "what's on my screen", "view my screen",
                        "Ekranımda ne görüyorsun", "ekranımdaki yazıyı oku"):
            with self.subTest(request=request):
                self.assertRegex(request, SCREEN_REQUEST_RE)
        for request in ("bu soruyu çöz", "solve this problem", "merhaba", "ekranı kapatınca ne olur",
                        "what is screen resolution?", "explain screen time",
                        "what is the screen resolution?", "explain the screen time",
                        "ekran çözünürlüğü nedir?"):
            with self.subTest(request=request):
                self.assertNotRegex(request, SCREEN_REQUEST_RE)

    def test_circle_questions_are_not_drawing_commands(self) -> None:
        for request in ("what does the circle on my screen mean?", "ekrandaki çember ne demek",
                        "What does the circle on this screen mean?", "ekrandaki daire ne anlama geliyor?"):
            with self.subTest(request=request):
                self.assertRegex(request, SCREEN_REQUEST_RE)
                self.assertNotRegex(request, VISUAL_REQUEST_RE)
        for request in ("circle the error on my screen", "ekrandaki hatayı daire içine al",
                        "Could you circle the error on my screen?", "Şu butonu işaretle",
                        "ekrandaki hatayı daire içine alır mısın?",
                        "ekrandaki hatayı daire içine alabilir misin?"):
            with self.subTest(request=request):
                self.assertRegex(request, VISUAL_REQUEST_RE)

    def test_underline_is_bounded_and_nonzero(self) -> None:
        payload = {"version": 1, "items": [
            {"kind": "underline", "x1": 0.1, "y1": 0.3, "x2": 0.8, "y2": 0.3},
            {"kind": "underline", "x1": 0.2, "y1": 0.3, "x2": 0.2, "y2": 0.3},
            {"kind": "underline", "x1": 0.1, "y1": 0.3, "x2": 1.2, "y2": 0.3},
        ]}
        _, items = _parse_visual_response("Answer. [[HELPIE_VISUAL]]" + json.dumps(payload))
        self.assertEqual([item["kind"] for item in items], ["underline"])
        self.assertEqual(_normalize_visual_items(items), items)


class EquationFixtureAcceptanceTests(unittest.TestCase):
    @staticmethod
    def frame(scale=100, scroll=0, zoom=1, hide_second=False, duplicate=False):
        from io import BytesIO
        from PIL import Image, ImageDraw, ImageFont
        factor = scale / 100
        image = Image.new("RGB", (round(800 * factor), round(450 * factor)), "white")
        draw = ImageDraw.Draw(image)
        font = ImageFont.load_default(size=round(36 * factor * zoom))
        positions = [(round(x * factor), round((130 - scroll) * factor)) for x in (35, 405)]
        texts = ("y = 2x + 1", "y = -3x + 4")
        boxes = [draw.textbbox(pos, text, font=font) for pos, text in zip(positions, texts)]
        draw.text(positions[0], texts[0], font=font, fill="black")
        if not hide_second:
            draw.text(positions[1], texts[1], font=font, fill="black")
            if duplicate:
                draw.text((positions[1][0], positions[1][1] + round(100 * factor)),
                          texts[1], font=font, fill="black")
        out = BytesIO()
        image.save(out, "PNG")
        return out.getvalue(), boxes, image.size

    def test_second_target_note_and_tracking_at_simulated_scales(self):
        from scroll_anchor import make_anchor, scroll_shift
        for scale in (100, 125, 150):
            with self.subTest(scale=scale):
                image, boxes, (w, h) = self.frame(scale)
                left, top, right, bottom = boxes[1]
                line = {"kind": "underline", "label": "", "x1": left / w, "x2": right / w,
                        "y1": (bottom + 4) / h, "y2": (bottom + 4) / h}
                note = {"kind": "equation", "x": .25, "y": .5, "text": "slope = -3"}
                self.assertEqual(_normalize_visual_items([line, note]), [line, note])
                self.assertGreater(line["x1"], boxes[0][2] / w)
                anchor = make_anchor(image, [line])
                self.assertIsNotNone(anchor)
                self.assertEqual(scroll_shift(anchor, image), (0, 0))
                moved, _, _ = self.frame(scale, scroll=32)
                self.assertEqual(scroll_shift(anchor, moved), (0, -round(32 * scale / 100) / h))
                for changed in (self.frame(scale, zoom=1.5)[0],
                                self.frame(scale, hide_second=True)[0],
                                self.frame(scale, duplicate=True)[0]):
                    self.assertIsNone(scroll_shift(anchor, changed))

    def test_absent_target_does_not_match_first_equation(self):
        from scroll_anchor import make_anchor, scroll_shift
        image, boxes, (w, h) = self.frame()
        left, _, right, bottom = boxes[1]
        line = {"kind": "underline", "x1": left / w, "x2": right / w,
                "y1": (bottom + 4) / h, "y2": (bottom + 4) / h}
        anchor = make_anchor(image, [line])
        self.assertIsNotNone(anchor)
        self.assertIsNone(scroll_shift(anchor, self.frame(hide_second=True)[0]))


if __name__ == "__main__":
    unittest.main()
