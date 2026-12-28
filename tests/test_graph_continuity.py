from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "core"))
from brain import _sample_graph  # noqa: E402


class GraphContinuityTests(unittest.TestCase):
    def test_squared_pole_between_samples_is_not_joined(self):
        segments = _sample_graph("1/(x-0.078125)^2")
        pole = (0.078125 + 5) / 10
        self.assertTrue(any(segment[-1][0] < pole for segment in segments))
        self.assertTrue(any(segment[0][0] > pole for segment in segments))
        self.assertFalse(any(segment[0][0] < pole < segment[-1][0] for segment in segments))

    def test_off_center_pole_is_not_joined(self):
        segments = _sample_graph("1/(x-0.03)^2")
        pole = (0.03 + 5) / 10
        self.assertFalse(any(segment[0][0] < pole < segment[-1][0] for segment in segments))

    def test_smooth_quadratic_remains_connected(self):
        segments = _sample_graph("x^2")
        self.assertEqual(len(segments), 1)
        self.assertEqual(len(segments[0]), 65)


if __name__ == "__main__":
    unittest.main()
