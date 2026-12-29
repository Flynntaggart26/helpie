from __future__ import annotations

import sys
import tempfile
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "core"))
import desktop_guard as guard
import desktop_inspection as inspection
from desktop_plan import build_plan, check_step


class ControlIdentityTests(unittest.TestCase):
    def test_native_window_pid_change_blocks_dispatch(self):
        actions = Mock()
        actions.list_windows.return_value = [SimpleNamespace(hwnd=1, title="A")]
        actions._window_pid.return_value = 2
        adapter = inspection.DesktopPlanAdapter(actions)
        step = build_plan([{"name": "verify_window", "args": {"name": "A"}}]).steps[0]
        snapshot = adapter.read(step, None)
        actions._window_pid.return_value = 3
        with self.assertRaises(ValueError):
            adapter.execute(step, snapshot, threading.Event())

    def test_control_identity(self):
        with tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parents[1]) as directory:
            self.assertTrue(Path(directory).is_dir())
            self.assertEqual(check_step((1, 2, "A", "f"), (1, 3, "A", "f"), False), "stop")
            self.assertEqual(check_step((1, 2, "A", "f"), (1, 2, "A", "f"), False), "next")
            self.assertEqual(check_step((1, 2, "A", "f"), (1, 2, "A", "f"), True), "stop")
            for actual in ((9, 2, "A", "f"), (1, 2, "B", "f"), (1, 2, "A", "g"), None):
                with self.subTest(actual=actual):
                    self.assertEqual(check_step((1, 2, "A", "f"), actual, False), "stop")

    def test_nine_steps_rejected(self):
        with self.assertRaises(ValueError):
            build_plan([{"name": "open_app", "args": {"app": "Notepad"}}] * 9)

    def test_handoff_deadline_prevents_write(self):
        clock = [0.0]
        class Stop:
            def is_set(self):
                return False

            def wait(self, seconds):
                clock[0] += seconds

        desktop = Mock()
        desktop.read.return_value = (1, 2, "A", "f")
        desktop.verify.return_value = True
        desktop.draft_ready.side_effect = lambda *_: clock[0] >= 12
        plan = build_plan([
            {"name": "verify_window", "args": {"name": "A"}},
            {"name": "draft_text", "args": {"window": "A", "field": "Text editor", "text": "Synthetic"}},
        ])
        runner = guard.DesktopTaskRunner(desktop, Mock())
        stop = Stop()
        runner._active = True
        runner._stop = stop
        runner._status.update(task_id="test")
        with patch.object(guard, "time", SimpleNamespace(monotonic=lambda: clock[0])):
            runner._run("test", plan, stop)
        self.assertEqual([call.args[0].name for call in desktop.execute.call_args_list], ["verify_window"])
        self.assertEqual(runner.status()["state"], "paused")

    def test_cancel_after_second_read_prevents_dispatch(self):
        desktop = Mock()
        stop = threading.Event()
        def read(*_):
            stop.set()
            return (1, 2, "A", "f")
        desktop.read.side_effect = read
        plan = build_plan([{"name": "verify_window", "args": {"name": "A"}}])
        runner = guard.DesktopTaskRunner(desktop, Mock())
        runner._active = True
        runner._stop = stop
        runner._status.update(task_id="test")
        runner._run("test", plan, stop)
        desktop.execute.assert_not_called()

    def test_handoff_expiring_during_identity_read_prevents_write(self):
        clock = [0.0]
        desktop = Mock()
        desktop.draft_ready.return_value = True
        desktop.verify.return_value = True
        def read(step, previous):
            if step.name == "draft_text":
                clock[0] = 12.0
            return (1, 2, "A", "f")
        desktop.read.side_effect = read
        plan = build_plan([
            {"name": "verify_window", "args": {"name": "A"}},
            {"name": "draft_text", "args": {"window": "A", "field": "Text editor", "text": "Synthetic"}},
        ])
        runner = guard.DesktopTaskRunner(desktop, Mock())
        stop = threading.Event()
        runner._active = True
        runner._stop = stop
        runner._status.update(task_id="test")
        with patch.object(guard, "time", SimpleNamespace(monotonic=lambda: clock[0])):
            runner._run("test", plan, stop)
        self.assertEqual([call.args[0].name for call in desktop.execute.call_args_list], ["verify_window"])
        self.assertEqual(runner.status()["state"], "paused")

    def test_handoff_deadline_remains_active_inside_dispatch(self):
        clock = [0.0]
        desktop = Mock()
        desktop.read.return_value = (1, 2, "A", "f")
        desktop.draft_ready.return_value = True
        desktop.verify.return_value = True
        desktop.read_result.return_value = "Synthetic"
        writes = []
        def execute(step, snapshot, stop):
            if step.name == "draft_text":
                clock[0] = 12.0
                if not stop.is_set():
                    writes.append(step.name)
            return True
        desktop.execute.side_effect = execute
        plan = build_plan([
            {"name": "verify_window", "args": {"name": "A"}},
            {"name": "draft_text", "args": {"window": "A", "field": "Text editor", "text": "Synthetic"}},
        ])
        runner = guard.DesktopTaskRunner(desktop, Mock())
        stop = threading.Event()
        runner._active = True
        runner._stop = stop
        runner._status.update(task_id="test")
        with patch.object(guard, "time", SimpleNamespace(monotonic=lambda: clock[0])):
            runner._run("test", plan, stop)
        self.assertEqual(writes, [])


if __name__ == "__main__":
    unittest.main()
