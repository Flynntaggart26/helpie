from __future__ import annotations

import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "core"))
import desktop_guard as guard
import desktop_inspection as inspection
from approval_drafts import DesktopPlanDrafts


class SyntheticAdapter:
    def __init__(self, observed):
        self.observed = observed
        self.calls = []
        self.reading = threading.Event()
        self.release = threading.Event()
        self.block = False

    def read(self, step, previous):
        return ("synthetic", step.name)

    def execute(self, step, snapshot, stop):
        self.calls.append(step.name)
        return True

    def verify(self, step, snapshot, result, deadline, stop):
        return True

    def read_result(self, step, snapshot, deadline, stop):
        self.reading.set()
        if self.block:
            self.release.wait(2)
        return self.observed


class ControlResultTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parent)
        self.addCleanup(self.temp.cleanup)
        self.fixture = Path(self.temp.name) / "field.txt"
        self.fixture.write_text("draft", encoding="utf-8")

    def test_control_result(self):
        self.assertTrue(guard.verify_result("draft", "draft"))
        self.assertFalse(guard.verify_result("draft", "wrong"))
        self.assertFalse(guard.verify_result("draft", None))

    def run_plan(self, adapter, escape=None):
        drafts = DesktopPlanDrafts()
        token, _ = drafts.prepare([
            {"name": "verify_window", "args": {"name": "Synthetic window"}},
            {"name": "draft_text", "args": {"window": "Synthetic window",
                "field": "Text editor", "text": "draft"}},
            {"name": "open_app", "args": {"app": "Notepad"}},
        ])
        self.audit = Mock()
        runner = guard.DesktopTaskRunner(adapter, self.audit, escape_reader=escape)
        status = runner.start(token, drafts)
        return runner, status["task_id"]

    def finish(self, runner):
        deadline = time.monotonic() + 2
        while runner.status()["state"] in {"running", "stopping"} and time.monotonic() < deadline:
            time.sleep(0.005)
        return runner.status()["state"]

    def test_wrong_content_stops_without_retry(self):
        adapter = SyntheticAdapter("wrong")
        with patch.object(guard, "VERIFY_SECONDS", 0.03):
            runner, _ = self.run_plan(adapter)
            self.assertEqual(self.finish(runner), "paused")
        self.assertEqual(adapter.calls, ["verify_window", "draft_text"])
        self.assertNotIn("draft", str(self.audit.call_args_list))

    def test_unreadable_field_stops_without_retry(self):
        adapter = SyntheticAdapter(None)
        with patch.object(guard, "VERIFY_SECONDS", 0.03):
            runner, _ = self.run_plan(adapter)
            self.assertEqual(self.finish(runner), "paused")
        self.assertEqual(adapter.calls, ["verify_window", "draft_text"])

    def test_escape_late_success_never_advances(self):
        adapter = SyntheticAdapter("draft")
        adapter.block = True
        escape = threading.Event()
        runner, _ = self.run_plan(adapter, escape.is_set)
        self.assertTrue(adapter.reading.wait(2))
        try:
            escape.set()
            deadline = time.monotonic() + 1
            while runner.status()["state"] == "running" and time.monotonic() < deadline:
                time.sleep(0.005)
        finally:
            adapter.release.set()
        self.assertEqual(self.finish(runner), "stopped")
        self.assertEqual(adapter.calls, ["verify_window", "draft_text"])

    def test_matching_content_advances_once(self):
        adapter = SyntheticAdapter(self.fixture.read_text(encoding="utf-8"))
        runner, _ = self.run_plan(adapter)
        self.assertEqual(self.finish(runner), "complete")
        self.assertEqual(adapter.calls, ["verify_window", "draft_text", "open_app"])

    def test_draft_requires_observed_result_before_any_dispatch(self):
        for reader in (None, False):
            with self.subTest(reader=reader):
                adapter = SyntheticAdapter("draft")
                adapter.read_result = reader
                drafts = DesktopPlanDrafts()
                token, _ = drafts.prepare([
                    {"name": "verify_window", "args": {"name": "Synthetic window"}},
                    {"name": "draft_text", "args": {"window": "Synthetic window",
                        "field": "Text editor", "text": "draft"}},
                ])
                runner = guard.DesktopTaskRunner(adapter, Mock())
                with self.assertRaises(ValueError):
                    runner.start(token, drafts)
                self.assertEqual(adapter.calls, [])
                self.assertEqual(runner.status()["state"], "idle")

    def test_native_adapter_reads_only_same_focused_field(self):
        identity = ((1, 2), "insert", "Text editor")
        window = (7, 42, "Synthetic window")
        step = SimpleNamespace(argument=lambda key: "Text editor")
        adapter = inspection.DesktopPlanAdapter(Mock())
        pattern = SimpleNamespace(CurrentIsReadOnly=False, CurrentValue="wrong")
        element = Mock()
        element.GetCurrentPattern.return_value.QueryInterface.return_value = pattern
        uia = SimpleNamespace(UIA_ValuePatternId=1, IUIAutomationValuePattern=2)
        automation = Mock()
        automation.CompareElements.return_value = True
        def run_uia(hwnd, operation, stop, **kwargs):
            return operation(uia, automation, None, stop)
        with patch.object(inspection, "_run_uia", side_effect=run_uia), \
             patch.object(inspection, "_elements", return_value=[element]), \
             patch.object(inspection, "_identity", return_value=identity), \
             patch.object(adapter, "_window", return_value=window), \
             patch.object(inspection, "_foreground_window", return_value=7):
            stop = threading.Event()
            observed = adapter.read_result(step, (window, identity), time.monotonic() + 1, stop)
            self.assertEqual(observed, "wrong")
            self.assertFalse(guard.verify_result("draft", observed))
            pattern.CurrentValue = "draft"
            self.assertTrue(guard.verify_result("draft", adapter.read_result(
                step, (window, identity), time.monotonic() + 1, stop)))
            self.assertIsNone(adapter.read_result(step, (window, ((9,), "insert", "Text editor")),
                                                  time.monotonic() + 1, stop))
            stop.set()
            self.assertIsNone(adapter.read_result(step, (window, identity), time.monotonic() + 1, stop))

    def test_stop_acknowledged_even_if_display_cleanup_fails(self):
        import server
        handler = server.Handler.__new__(server.Handler)
        handler.app = SimpleNamespace(desktop_tasks=Mock(), clear_visual_annotations=Mock(
            side_effect=RuntimeError("synthetic display failure")))
        handler.app.desktop_tasks.stop.return_value = {"state": "stopping"}
        handler.path = "/api/desktop/stop"
        handler._trusted_local_request = Mock(return_value=True)
        handler._authorized_api = Mock(return_value=True)
        handler._body = Mock(return_value={"task_id": "synthetic"})
        handler._json = Mock()
        handler.do_POST()
        handler.app.desktop_tasks.stop.assert_called_once_with("synthetic")
        handler._json.assert_called_once_with({"state": "stopping"})


if __name__ == "__main__":
    unittest.main()
