from __future__ import annotations

import sys
import unittest
from dataclasses import FrozenInstanceError
from pathlib import Path
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "core"))
from desktop_plan import build_plan, can_start
from approval_drafts import DesktopPlanDrafts
import approval_drafts
from desktop_guard import DesktopTaskRunner


def steps():
    return [
        {"name": "open_app", "args": {"app": "Notepad"}},
        {"name": "verify_window", "args": {"name": "Untitled - Notepad"}},
        {"name": "draft_text", "args": {
            "window": "Untitled - Notepad", "field": "Text editor", "text": "Synthetic draft"
        }},
    ]


class DesktopPlanTests(unittest.TestCase):
    def test_desktop_plan(self):
        self.assertFalse(can_start(1, False, True))
        self.assertFalse(can_start(9, True, True))
        self.assertFalse(can_start(2, True, False))
        self.assertTrue(can_start(2, True, True))

    def test_desktop_plan_1(self):
        drafts = DesktopPlanDrafts()
        token, _plan = drafts.prepare(steps())
        with self.assertRaises(ValueError):
            drafts.consume("unapproved")
        self.assertEqual(drafts.consume(token).steps[0].name, "open_app")

    def test_desktop_plan_2(self):
        for count in (0, 9, -1, True, "2"):
            self.assertFalse(can_start(count, True, True))
        for raw in (steps() * 3, [{"name": "unknown", "args": {}}]):
            with self.assertRaises(ValueError):
                build_plan(raw)

    def test_snapshot_and_changed_plan_invalidate_approval(self):
        raw = steps()
        drafts = DesktopPlanDrafts()
        token, plan = drafts.prepare(raw)
        raw[2]["args"]["text"] = "Changed"
        self.assertIn("Synthetic draft", plan.preview)
        with self.assertRaises(FrozenInstanceError):
            plan.steps[0].name = "close_app"
        new_token, new_plan = drafts.prepare(raw)
        self.assertNotEqual(plan, new_plan)
        with self.assertRaises(ValueError):
            drafts.consume(token)
        self.assertEqual(drafts.consume(new_token), new_plan)
        with self.assertRaises(ValueError):
            drafts.consume(new_token)

    def test_policy_and_structure(self):
        for source in ("direct", "model"):
            self.assertEqual(len(build_plan(steps(), source=source).steps), 3)
            for name in ("delete", "pay", "send", "publish", "run_command", "elevate", "close_app"):
                with self.subTest(source=source, name=name), self.assertRaises(ValueError):
                    build_plan([{"name": name, "args": {}}], source=source)
        for field in ("Password", "Credit card", "API key", "Send", "Metin\npassword"):
            raw = steps()
            raw[2]["args"]["field"] = field
            with self.assertRaises(ValueError):
                build_plan(raw)
        with self.assertRaises(ValueError):
            build_plan([{"name": "open_app", "args": {"app": "powershell"}}])
        with self.assertRaises(ValueError):
            build_plan([steps()[2]])

    def test_preview_contains_target_and_expected_result(self):
        plan = build_plan(steps())
        for step in plan.steps:
            self.assertTrue(step.target)
            self.assertTrue(step.expected)
            self.assertTrue(step.preview)
        self.assertIn("Synthetic draft", plan.preview)

    def test_expiry_cancel_and_invalid_replacement(self):
        drafts = DesktopPlanDrafts()
        with patch.object(approval_drafts.time, "monotonic", side_effect=[10, 70]):
            token, _ = drafts.prepare(steps())
            with self.assertRaises(ValueError):
                drafts.consume(token)
        token, _ = drafts.prepare(steps())
        with self.assertRaises(ValueError):
            drafts.prepare([{"name": "send", "args": {}}])
        with self.assertRaises(ValueError):
            drafts.consume(token)
        token, _ = drafts.prepare(steps())
        drafts.cancel(token)
        with self.assertRaises(ValueError):
            drafts.consume(token)

    def test_server_preview_never_executes_and_requires_authorization(self):
        import server
        handler = server.Handler.__new__(server.Handler)
        handler.app = Mock()
        handler.app.desktop_plan_drafts = DesktopPlanDrafts()
        handler.app.desktop_tasks = DesktopTaskRunner(Mock(), Mock())
        handler.path = "/api/desktop-plans/prepare"
        handler._trusted_local_request = Mock(return_value=True)
        handler._authorized_api = Mock(return_value=False)
        handler._body = Mock(return_value={"steps": steps()})
        handler._json = Mock()
        handler.do_POST()
        handler._body.assert_not_called()
        handler._authorized_api.return_value = True
        with patch.object(server.audit, "log") as audit:
            handler.do_POST()
        payload = handler._json.call_args.args[0]
        self.assertEqual(len(payload["steps"]), 3)
        self.assertIn("Synthetic draft", payload["preview"])
        self.assertNotIn("Synthetic draft", str(audit.call_args))
        handler.app.brain._dispatch.assert_not_called()
        handler.app.desktop_actions.confirm.assert_not_called()
        handler.path = "/api/desktop-plans/cancel"
        handler._body.return_value = {"token": payload["token"]}
        handler.do_POST()
        with self.assertRaises(ValueError):
            handler.app.desktop_plan_drafts.consume(payload["token"])
