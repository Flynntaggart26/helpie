from __future__ import annotations

import sys
import threading
import time
import types
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "core"))
import desktop_inspection as desktop


class Element:
    def __init__(self, kind=2, runtime=(1, 2), name="Field"):
        self.CurrentControlType = kind
        self.CurrentIsPassword = False
        self.CurrentIsEnabled = True
        self.CurrentIsOffscreen = False
        self.CurrentName = name
        self.runtime = runtime
        self.pattern = Mock(CurrentIsReadOnly=False, CurrentValue="")

    def GetRuntimeId(self):
        return self.runtime

    def GetCurrentPattern(self, _pattern):
        return types.SimpleNamespace(QueryInterface=lambda _interface: self.pattern)


class DesktopActionTests(unittest.TestCase):
    def setUp(self):
        for name, value in (("_foreground_window", 99), ("_last_input_tick", 1),
                            ("escape_pressed", False), ("switch_keys_down", False)):
            guard = patch.object(desktop, name, return_value=value)
            guard.start()
            self.addCleanup(guard.stop)
        class FixtureGuard:
            def __init__(self, stop):
                self.switched = threading.Event()
                self.switched.set()
            def __enter__(self):
                return self
            def __exit__(self, *_args):
                pass
        guard = patch.object(desktop, "SwitchGuard", FixtureGuard)
        guard.start()
        self.addCleanup(guard.stop)
        self.windows = [types.SimpleNamespace(hwnd=7, title="Fixture")]
        self.selections = desktop.WindowSelections(lambda: self.windows, lambda _: 42)
        self.window_token = self.selections.refresh()[0][0]["token"]
        self.audit = Mock()
        self.actions = desktop.DesktopActions(self.selections, self.audit)

    def control(self, kind="insert"):
        identity = ((1, 2), kind, "Field" if kind == "insert" else "Button")
        with patch.object(desktop, "review_controls", return_value=[
            {"identity": identity, "type": kind, "name": identity[2]}]):
            return self.actions.review(self.window_token)[0]["token"], identity

    def wait_result(self):
        deadline = time.monotonic() + 2
        while self.actions.status()["state"] == "armed" and time.monotonic() < deadline:
            time.sleep(0.005)
        return self.actions.status()["state"]

    def test_one_use_unicode_and_exact_target(self):
        control, identity = self.control()
        token, preview = self.actions.prepare(control, "Merhaba dünya 👋")
        self.assertIn("Merhaba dünya 👋", preview)
        self.assertIn("Fixture", preview)
        with patch.object(desktop, "_foreground_window", return_value=7), \
             patch.object(desktop, "escape_pressed", return_value=False), \
             patch.object(desktop, "perform_control", return_value="Inserted") as perform:
            self.actions.confirm(token)
            with self.assertRaises(ValueError):
                self.actions.confirm(token)
            self.assertEqual(self.wait_result(), "complete")
        self.assertEqual(perform.call_args.args[:3], (7, identity, "Merhaba dünya 👋"))

    def test_expired_changed_and_cancelled(self):
        control, _ = self.control()
        with patch.object(desktop.time, "monotonic", return_value=10**12):
            with self.assertRaises(ValueError):
                self.actions.prepare(control, "text")
        token, _ = self.actions.prepare(control, "text")
        self.windows[0].title = "Changed"
        with patch.object(desktop, "escape_pressed", return_value=False):
            self.actions.confirm(token)
            self.assertEqual(self.wait_result(), "cancelled")
        self.windows[0].title = "Fixture"
        control, _ = self.control()
        token, _ = self.actions.prepare(control, "text")
        self.actions.cancel()
        with self.assertRaises(ValueError):
            self.actions.confirm(token)

    def test_escape_and_uncertain_result(self):
        control, _ = self.control("click")
        token, _ = self.actions.prepare(control, None)
        with patch.object(desktop, "escape_pressed", return_value=True), \
             patch.object(desktop, "perform_control") as perform:
            self.actions.confirm(token)
            self.assertEqual(self.wait_result(), "cancelled")
            perform.assert_not_called()
        control, _ = self.control("click")
        token, _ = self.actions.prepare(control, None)
        with patch.object(desktop, "escape_pressed", return_value=False), \
             patch.object(desktop, "_foreground_window", return_value=7), \
             patch.object(desktop, "perform_control", side_effect=desktop.ActionUncertain):
            self.actions.confirm(token)
            self.assertEqual(self.wait_result(), "unknown")

    def test_invalid_text_and_click_payload(self):
        control, _ = self.control()
        for text in ("", "a\nb", "\u202eabc", "x" * 501, None):
            with self.subTest(text=text), self.assertRaises(ValueError):
                self.actions.prepare(control, text)
        control, _ = self.control("click")
        with self.assertRaises(ValueError):
            self.actions.prepare(control, "text")

    def test_unsafe_or_ambiguous_window_titles_are_rejected(self):
        for title in ("Fixture\nText: forged", "x" * 201, "Fixture\u202eabc"):
            self.windows[0].title = title
            token = self.selections.refresh()[0][0]["token"]
            with self.assertRaises(ValueError):
                self.selections.title(token)
        self.windows[:] = [types.SimpleNamespace(hwnd=7, title="Same"),
                           types.SimpleNamespace(hwnd=8, title="Same")]
        token = self.selections.refresh()[0][0]["token"]
        with self.assertRaises(ValueError):
            self.selections.title(token)

    def test_no_keyboard_switch_never_invokes(self):
        class NoSwitch:
            def __init__(self, _stop):
                self.switched = threading.Event()
            def __enter__(self):
                return self
            def __exit__(self, *_args):
                pass
        control, _ = self.control("click")
        token, _ = self.actions.prepare(control, None)
        with patch.object(desktop, "SwitchGuard", NoSwitch), \
             patch.object(desktop, "_foreground_window", return_value=7), \
             patch.object(desktop, "perform_control") as perform:
            self.actions.confirm(token)
            self.assertEqual(self.wait_result(), "cancelled")
            perform.assert_not_called()

    def test_actionable_names_reject_controls_and_duplicates(self):
        uia = types.SimpleNamespace(UIA_ButtonControlTypeId=1, UIA_EditControlTypeId=2)
        first, second = Element(1, (1,), "Save"), Element(1, (2,), "Save")
        unsafe = Element(1, (3,), "Save\nText: forged")
        long_name = Element(1, (4,), "x" * 121)
        self.assertIsNone(desktop._identity(unsafe, uia))
        self.assertIsNone(desktop._identity(long_name, uia))
        def run(_hwnd, operation, stop, **_kwargs):
            return operation(uia, None, None, stop)
        with patch.object(desktop, "_run_uia", side_effect=run), \
             patch.object(desktop, "_elements", side_effect=lambda *_: iter([first, second])):
            self.assertEqual(desktop.review_controls(7), [])

    def test_action_traversal_excludes_window_frame_buttons(self):
        root = Element(50032, (1,), "Window")
        button = Element(1, (2,), "Save")
        title = Element(50037, (3,), "")
        close = Element(1, (4,), "Close")
        children = {root: [button, title], title: [close]}
        siblings = {button: title}
        walker = types.SimpleNamespace(
            GetFirstChildElement=lambda e: next(iter(children.get(e, [])), None),
            GetNextSiblingElement=lambda e: siblings.get(e),
        )
        uia = types.SimpleNamespace(UIA_TitleBarControlTypeId=50037)
        automation = types.SimpleNamespace(ControlViewWalker=walker)
        self.assertEqual(list(desktop._elements(uia, automation, root)), [root, button])

    def test_failed_input_probe_does_not_lock_automation_gate(self):
        with patch.object(desktop.os, "name", "posix"), \
             patch.object(desktop, "_last_input_tick", side_effect=RuntimeError("probe failed")):
            with self.assertRaises(RuntimeError):
                desktop._run_uia(7, Mock(), threading.Event(), guard_input=True)
        self.assertFalse(desktop._inspection_gate.locked())

    def test_runtime_identity_focus_readonly_and_partial_failure(self):
        uia = types.SimpleNamespace(UIA_ButtonControlTypeId=1, UIA_EditControlTypeId=2,
            UIA_InvokePatternId=3, IUIAutomationInvokePattern=4, UIA_ValuePatternId=5,
            IUIAutomationValuePattern=6)
        field = Element()
        automation = types.SimpleNamespace(GetFocusedElement=lambda: field,
            CompareElements=lambda a, b: a is b)
        identity = ((1, 2), "insert", "Field")
        def run(_hwnd, operation, stop, **_kwargs):
            return operation(uia, automation, field, stop)
        with patch.object(desktop, "_run_uia", side_effect=run), \
             patch.object(desktop, "_elements", side_effect=lambda *_: iter([field])), \
             patch.object(desktop, "_foreground_window", return_value=7), \
             patch.object(desktop, "escape_pressed", return_value=False):
            perform = lambda: desktop.perform_control(7, identity, "şöyle", lambda: True, threading.Event())
            self.assertIn("inserted", perform())
            field.pattern.SetValue.assert_called_once_with("şöyle")
            field.pattern.reset_mock()
            field.runtime = (2, 3)
            with self.assertRaises(ValueError):
                perform()
            field.runtime = (1, 2)
            automation.GetFocusedElement = lambda: Element()
            with self.assertRaises(ValueError):
                perform()
            automation.GetFocusedElement = lambda: field
            field.pattern.CurrentValue = "existing"
            with self.assertRaises(ValueError):
                perform()
            field.pattern.CurrentValue = ""
            field.pattern.SetValue.side_effect = RuntimeError("provider failed")
            with self.assertRaises(desktop.ActionUncertain):
                perform()


if __name__ == "__main__":
    unittest.main()
