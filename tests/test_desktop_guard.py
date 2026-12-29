from __future__ import annotations

import sys
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "core"))
from desktop_guard import decision, DesktopTaskRunner
from approval_drafts import DesktopPlanDrafts
import desktop_guard as guard
import desktop_inspection as inspection


def steps():
    return [
        {"name": "open_app", "args": {"app": "Notepad"}},
        {"name": "verify_window", "args": {"name": "Untitled - Notepad"}},
        {"name": "draft_text", "args": {"window": "Untitled - Notepad", "field": "Text editor", "text": "Synthetic draft"}},
    ]


class Contract(unittest.TestCase):
    def test_desktop_guard(self):
        self.assertEqual(decision(False, False, True), "pause")
        self.assertEqual(decision(True, True, True), "stop")
        self.assertEqual(decision(True, False, False), "pause")
        self.assertEqual(decision(True, False, True), "next")

    def test_desktop_guard_1(self):
        self.assertEqual(decision(False, False, False), "pause")

    def test_desktop_guard_2(self):
        self.assertEqual(decision(False, True, False), "stop")


class FakeDesktop:
    def __init__(self):
        self.focus = "Untitled - Notepad"
        self.calls = []
        self.value = ""
        self.fail = False
        self.verify_ok = True

    def read(self, step, previous):
        if step.name == "draft_text" and self.focus != step.argument("window"):
            raise ValueError("Focus changed")
        return self.focus

    def execute(self, step, snapshot, stop):
        if stop.is_set():
            raise ValueError("Stopped")
        self.calls.append(step.name)
        if self.fail and step.name == "draft_text":
            raise RuntimeError("Provider may already have acted")
        if step.name == "draft_text":
            self.value = step.argument("text")
        return True

    def verify(self, step, snapshot, result, deadline=None, stop=None):
        return self.verify_ok

    def read_result(self, step, snapshot, deadline, stop):
        return self.value if self.verify_ok and not stop.is_set() else None


class RunnerTests(unittest.TestCase):
    def test_handoff_timeout_never_writes(self):
        self.desktop.draft_ready = lambda *_: False
        with patch.object(guard, "HANDOFF_SECONDS", 0):
            self.start()
            self.assertEqual(self.finished(), "paused")
        self.assertNotIn("draft_text", self.desktop.calls)
        self.assertEqual(self.runner.status()["focus_seconds"], 0)

    def test_handoff_waits_for_verified_editor_without_repeating_actions(self):
        waiting = threading.Event()
        ready = threading.Event()
        def focused(step, previous):
            self.assertEqual(previous[0].name, "verify_window")
            waiting.set()
            return ready.is_set()
        self.desktop.draft_ready = focused
        self.start()
        self.assertTrue(waiting.wait(1))
        self.assertNotIn("draft_text", self.desktop.calls)
        ready.set()
        self.assertEqual(self.finished(), "complete")
        self.assertEqual(self.desktop.calls.count("draft_text"), 1)

    def test_stop_during_handoff_never_types(self):
        waiting = threading.Event()
        self.desktop.draft_ready = lambda *_: bool(waiting.set())
        task = self.start()
        self.assertTrue(waiting.wait(1))
        self.runner.stop(task)
        self.assertEqual(self.finished(), "stopped")
        self.assertNotIn("draft_text", self.desktop.calls)

    def setUp(self):
        self.desktop = FakeDesktop()
        self.audit = Mock()
        self.runner = DesktopTaskRunner(self.desktop, self.audit)
        self.drafts = DesktopPlanDrafts()

    def start(self):
        token, _ = self.drafts.prepare(steps())
        status = self.runner.start(token, self.drafts)
        with self.assertRaises(ValueError):
            self.drafts.consume(token)
        return status["task_id"]

    def finished(self):
        deadline = time.monotonic() + 2
        while self.runner.status()["state"] in {"running", "stopping"} and time.monotonic() < deadline:
            time.sleep(0.005)
        return self.runner.status()["state"]

    def test_transfer_once_and_private_audit(self):
        self.start()
        self.assertEqual(self.finished(), "complete")
        self.assertEqual(self.desktop.calls, ["open_app", "verify_window", "draft_text"])
        self.assertEqual(self.desktop.value, "Synthetic draft")
        self.assertNotIn("Synthetic draft", str(self.audit.call_args_list))

    def test_two_synthetic_apps_transfer_approved_output_once(self):
        class TwoApps(FakeDesktop):
            def __init__(self):
                super().__init__()
                self.documents = {"Notepad": "Synthetic draft", "Word": ""}

            def read(self, step, previous):
                if step.name == "draft_text" and self.focus != "Untitled - Word":
                    raise ValueError("Focus changed")
                return self.focus

            def execute(self, step, snapshot, stop):
                self.calls.append(step.name)
                if step.name == "open_app":
                    self.focus = "Untitled - " + step.argument("app")
                if step.name == "draft_text":
                    self.documents["Word"] = step.argument("text")
                    self.value = self.documents["Word"]
                return True

        desktop = TwoApps()
        runner = DesktopTaskRunner(desktop, self.audit)
        raw = [
            {"name": "open_app", "args": {"app": "Notepad"}},
            {"name": "open_app", "args": {"app": "Word"}},
            {"name": "verify_window", "args": {"name": "Untitled - Word"}},
            {"name": "draft_text", "args": {"window": "Untitled - Word", "field": "Document body",
                                              "text": desktop.documents["Notepad"]}},
        ]
        token, _ = self.drafts.prepare(raw)
        runner.start(token, self.drafts)
        deadline = time.monotonic() + 2
        while runner.status()["state"] == "running" and time.monotonic() < deadline:
            time.sleep(0.005)
        self.assertEqual(runner.status()["state"], "complete")
        self.assertEqual(desktop.documents["Word"], desktop.documents["Notepad"])
        self.assertEqual(desktop.calls.count("draft_text"), 1)

    def test_focus_change_never_writes(self):
        self.desktop.focus = "Other window"
        self.start()
        self.assertEqual(self.finished(), "paused")
        self.assertNotIn("draft_text", self.desktop.calls)

    def test_failed_action_never_retried(self):
        self.desktop.fail = True
        self.start()
        self.assertEqual(self.finished(), "paused")
        self.assertEqual(self.desktop.calls.count("draft_text"), 1)

    def test_verification_timeout_never_retries_or_advances(self):
        self.desktop.verify_ok = False
        with patch.object(guard, "VERIFY_SECONDS", 0.03), patch.object(guard, "POLL_SECONDS", 0.005):
            self.start()
            self.assertEqual(self.finished(), "paused")
        self.assertEqual(self.desktop.calls, ["open_app"])

    def test_stop_and_stale_id_prevent_queue(self):
        entered, release = threading.Event(), threading.Event()
        original = self.desktop.execute
        def blocked(step, snapshot, stop):
            result = original(step, snapshot, stop)
            entered.set()
            release.wait(2)
            return result
        self.desktop.execute = blocked
        task_id = self.start()
        self.assertTrue(entered.wait(2))
        with self.assertRaises(ValueError):
            self.runner.stop("stale")
        self.runner.stop(task_id)
        release.set()
        self.assertEqual(self.finished(), "stopped")
        self.assertEqual(self.desktop.calls, ["open_app"])
        with self.assertRaises(ValueError):
            self.runner.stop(task_id)

    def test_escape_during_verification_stops_queue_and_releases_monitor(self):
        verifying, escape, read_after = threading.Event(), threading.Event(), threading.Event()
        reads = []
        def read_escape():
            reads.append(time.monotonic())
            if self.runner.status()["state"] in {"complete", "stopped", "paused"}:
                read_after.set()
            return escape.is_set()
        def verify(*args):
            verifying.set()
            return False
        self.desktop.verify = verify
        self.runner = DesktopTaskRunner(self.desktop, self.audit, escape_reader=read_escape)
        self.start()
        self.assertTrue(verifying.wait(2))
        escape.set()
        self.assertEqual(self.finished(), "stopped")
        self.assertEqual(self.desktop.calls, ["open_app"])
        count = len(reads)
        time.sleep(0.08)
        self.assertEqual(len(reads), count)
        self.assertFalse(read_after.is_set())

    def test_stale_escape_monitor_cannot_stop_current_task(self):
        entered, release = threading.Event(), threading.Event()
        def blocked(step, snapshot, stop):
            entered.set()
            release.wait(2)
            return True
        self.desktop.execute = blocked
        task_id = self.start()
        self.assertTrue(entered.wait(2))
        try:
            self.runner._stop_for_escape("old-task", threading.Event())
            self.assertEqual(self.runner.status()["state"], "running")
            self.assertFalse(self.runner._stop.is_set())
        finally:
            self.runner.stop(task_id)
            release.set()
        self.assertEqual(self.finished(), "stopped")

    def test_escape_monitor_runs_while_verification_is_blocked(self):
        verifying, release, escape = threading.Event(), threading.Event(), threading.Event()
        def verify(*args):
            verifying.set()
            release.wait(2)
            return True
        self.desktop.verify = verify
        self.runner = DesktopTaskRunner(self.desktop, self.audit, escape_reader=escape.is_set)
        self.start()
        self.assertTrue(verifying.wait(2))
        try:
            escape.set()
            deadline = time.monotonic() + 1
            while self.runner.status()["state"] == "running" and time.monotonic() < deadline:
                time.sleep(0.005)
            self.assertEqual(self.runner.status()["state"], "stopping")
        finally:
            release.set()
        self.assertEqual(self.finished(), "stopped")
        self.assertEqual(self.desktop.calls, ["open_app"])

    def test_unavailable_escape_monitor_stops_before_dispatch(self):
        reader = Mock(side_effect=RuntimeError("unavailable"))
        self.runner = DesktopTaskRunner(self.desktop, self.audit, escape_reader=reader)
        self.start()
        self.assertEqual(self.finished(), "stopped")
        self.assertEqual(self.desktop.calls, [])

    def test_changed_snapshot_pauses_before_dispatch(self):
        self.desktop.read = Mock(side_effect=["first", "second"])
        self.start()
        self.assertEqual(self.finished(), "paused")
        self.assertEqual(self.desktop.calls, [])

    def test_unapproved_token_never_starts(self):
        token, _ = self.drafts.prepare(steps())
        with self.assertRaises(ValueError):
            self.runner.start("unapproved", self.drafts)
        self.assertEqual(self.runner.status()["state"], "idle")
        self.assertEqual(self.desktop.calls, [])
        self.start()
        self.assertEqual(self.finished(), "complete")
        with self.assertRaises(ValueError):
            self.runner.start(token, self.drafts)

    def test_preview_rejected_while_running(self):
        entered, release = threading.Event(), threading.Event()
        original = self.desktop.execute
        def blocked(step, snapshot, stop):
            entered.set()
            release.wait(2)
            return original(step, snapshot, stop)
        self.desktop.execute = blocked
        task_id = self.start()
        self.assertTrue(entered.wait(2))
        try:
            with self.assertRaises(ValueError):
                self.runner.prepare(self.drafts, steps())
            self.runner.stop(task_id)
            with self.assertRaises(ValueError):
                self.runner.prepare(self.drafts, steps())
        finally:
            release.set()
        self.assertEqual(self.finished(), "stopped")
        token, _ = self.runner.prepare(self.drafts, steps())
        self.assertTrue(token)

    def test_server_rejects_preview_while_running(self):
        import server
        entered, release = threading.Event(), threading.Event()
        original = self.desktop.execute
        def blocked(step, snapshot, stop):
            entered.set()
            release.wait(2)
            return original(step, snapshot, stop)
        self.desktop.execute = blocked
        task_id = self.start()
        self.assertTrue(entered.wait(2))
        try:
            handler = server.Handler.__new__(server.Handler)
            handler.app = SimpleNamespace(desktop_tasks=self.runner, desktop_plan_drafts=self.drafts)
            handler.path = "/api/desktop-plans/prepare"
            handler._trusted_local_request = Mock(return_value=True)
            handler._authorized_api = Mock(return_value=True)
            handler._body = Mock(return_value={"steps": steps()})
            handler._json = Mock()
            with patch.object(server.audit, "log") as audit:
                handler.do_POST()
            self.assertEqual(handler._json.call_args.args[1], 400)
            audit.assert_not_called()
        finally:
            self.runner.stop(task_id)
            release.set()
        self.assertEqual(self.finished(), "stopped")


class NativeAdapterTests(unittest.TestCase):
    def test_escape_reader_clears_frame_only_on_stop_or_failure(self):
        import server
        app = Mock()
        with patch.object(server.desktop_inspection, "escape_pressed", side_effect=[False, True, OSError()]):
            self.assertFalse(server._desktop_escape_pressed(app))
            app.clear_visual_annotations.assert_not_called()
            self.assertTrue(server._desktop_escape_pressed(app))
            app.clear_visual_annotations.assert_called_once()
            with self.assertRaises(OSError):
                server._desktop_escape_pressed(app)
            self.assertEqual(app.clear_visual_annotations.call_count, 2)

    def test_plan_launch_uses_nonactivating_shell_without_watcher(self):
        import actions
        with patch.object(actions, "_shell_open", return_value=True) as launch, \
             patch.object(actions, "_launch") as legacy, \
             patch.object(actions, "_watch_launch") as watch, \
             patch.object(actions, "_minimize") as minimize, \
             patch.object(actions, "_restore") as restore:
            self.assertTrue(actions.open_desktop_app("Notepad"))
            launch.assert_called_once_with(actions.APPS["notepad"]["run"], show=actions.SW_SHOWMINNOACTIVE)
            for operation in (legacy, watch, minimize, restore):
                operation.assert_not_called()
            launch.reset_mock()
            self.assertFalse(actions.open_desktop_app("powershell"))
            launch.assert_not_called()

    def test_audit_records_only_valid_identifiers_and_state(self):
        import audit
        with patch.object(audit, "log") as log:
            audit.desktop_step("a" * 32, 0, "complete")
            audit.desktop_step("private text", 0, "complete")
            audit.desktop_step("a" * 32, 0, "private text")
        log.assert_called_once_with("Desktop task " + "a" * 32 + " step 1: complete",
                                    ok=True, source="action")

    def test_exact_window_and_focus_are_rechecked(self):
        actions = Mock()
        actions.resolve_app.return_value = "notepad"
        actions.APPS = {"notepad": {"proc": "notepad.exe"}}
        actions.list_windows.return_value = [SimpleNamespace(hwnd=7, title="Untitled - Notepad")]
        actions._window_pid.return_value = 42
        actions._process_name.return_value = "notepad.exe"
        actions.open_desktop_app.return_value = True
        adapter = inspection.DesktopPlanAdapter(actions)
        plan = DesktopPlanDrafts()
        token, _ = plan.prepare(steps())
        opened, verified, draft = plan.consume(token).steps
        identity = ((1, 2), "insert", "Text editor")
        with patch.object(inspection, "_foreground_window", return_value=7) as foreground, \
             patch.object(inspection, "_plan_field", return_value=identity) as field, \
             patch.object(inspection, "perform_control", return_value="Inserted") as perform:
            stop = threading.Event()
            first = adapter.read(opened, None)
            self.assertTrue(adapter.execute(opened, first, stop))
            self.assertTrue(adapter.verify(opened, first, True))
            window = adapter.read(verified, (opened, first, True))
            self.assertTrue(adapter.draft_ready(draft, (verified, window, True)))
            with patch.object(inspection, "_foreground_window", return_value=85):
                self.assertFalse(adapter.draft_ready(draft, (verified, window, True)))
            with self.assertRaises(ValueError):
                adapter.draft_ready(draft, (verified, (7, 999, window[2]), True))
            self.assertTrue(adapter.verify(verified, window, True))
            snapshot = adapter.read(draft, (verified, window, True))
            foreground.return_value = 8
            with self.assertRaises(ValueError):
                adapter.execute(draft, snapshot, stop)
            perform.assert_not_called()
            foreground.return_value = 7
            adapter.execute(draft, snapshot, stop)
            self.assertTrue(adapter.verify(draft, snapshot, True))
            self.assertEqual(field.call_args.args[2], "Synthetic draft")
            self.assertEqual(perform.call_count, 1)
            actions.list_windows.return_value.append(SimpleNamespace(hwnd=8, title="Untitled - Notepad"))
            with self.assertRaises(ValueError):
                adapter.read(verified, (opened, first, True))

    def test_server_requires_exact_fields_and_local_authorization(self):
        import server
        handler = server.Handler.__new__(server.Handler)
        handler.app = Mock()
        handler.path = "/api/desktop-plans/confirm"
        handler._trusted_local_request = Mock(return_value=True)
        handler._authorized_api = Mock(return_value=False)
        handler._body = Mock(return_value={"token": "approved", "steps": []})
        handler._json = Mock()
        handler.do_POST()
        handler.app.desktop_tasks.start.assert_not_called()
        handler._authorized_api.return_value = True
        handler.do_POST()
        handler.app.desktop_tasks.start.assert_not_called()
        handler._body.return_value = {"token": "approved"}
        with patch.object(server, "_confirm_desktop_task",
                          side_effect=lambda app, token: app.desktop_tasks.start(token, app.desktop_plan_drafts)):
            handler.do_POST()
        handler.app.desktop_tasks.start.assert_called_once_with("approved", handler.app.desktop_plan_drafts)
        handler.path = "/api/desktop/stop"
        handler._body.return_value = {"task_id": "id", "extra": True}
        handler.do_POST()
        handler.app.desktop_tasks.stop.assert_not_called()
        handler._body.return_value = {"task_id": "id"}
        handler.do_POST()
        handler.app.desktop_tasks.stop.assert_called_once_with("id")

    def test_task_requires_visible_stop_control_before_start(self):
        import server
        app = SimpleNamespace(desktop_actions=Mock(), desktop_tasks=Mock(),
                              desktop_plan_drafts=Mock(), desktop_indicator_ready=Mock())
        app.desktop_actions.status.return_value = {"state": "idle"}
        app.desktop_tasks.status.return_value = {"state": "idle", "task_id": None}
        app.desktop_indicator_ready.wait.return_value = False
        with patch.object(server.desktop_shell, "available", return_value=True), \
             patch.object(server.desktop_shell, "request", return_value=True) as shell, \
             patch.object(server.threading, "Thread") as thread:
            with self.assertRaises(RuntimeError):
                server._confirm_desktop_task(app, "token")
            app.desktop_tasks.start.assert_not_called()
            self.assertEqual(shell.call_args.args, ("hide-desktop-action",))
            app.desktop_indicator_ready.wait.return_value = True
            app.desktop_tasks.start.return_value = {"state": "running"}
            self.assertEqual(server._confirm_desktop_task(app, "token"), {"state": "running"})
            self.assertEqual(app.desktop_indicator_mode, "task")
            app.desktop_tasks.start.assert_called_once_with("token", app.desktop_plan_drafts)
            thread.return_value.start.assert_called_once()
