from __future__ import annotations

import sys
import unittest
from pathlib import Path
from unittest.mock import Mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "core"))
from server import generate_paper_graph, standalone_graph_request  # noqa: E402


class PaperGraphTests(unittest.TestCase):
    def test_text_only_graph_validates_model_output(self):
        llm = Mock(available=True)
        llm.chat.return_value = ('A parabola. [[HELPIE_VISUAL]]'
            '{"version":1,"items":[{"kind":"graph","x":0.1,"y":0.1,'
            '"width":0.8,"height":0.8,"expression":"x^2"}]}')
        self.assertTrue(standalone_graph_request("Draw a graph of x squared"))
        self.assertFalse(standalone_graph_request("Draw a graph on my screen"))
        answer, graphs = generate_paper_graph(llm, "Draw a graph of x squared")
        self.assertEqual(answer, "A parabola.")
        self.assertEqual(graphs[0]["kind"], "graph")
        self.assertIn("segments", graphs[0])
        llm.chat.assert_called_once()

    def test_invalid_graph_is_not_presented(self):
        llm = Mock(available=True)
        llm.chat.return_value = 'Bad [[HELPIE_VISUAL]]{"version":1,"items":[{"kind":"graph","expression":"__import__()"}]}'
        self.assertEqual(generate_paper_graph(llm, "Draw a graph")[1], [])


if __name__ == "__main__":
    unittest.main()
