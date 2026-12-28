import sys
import threading
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "core"))

import approval_drafts
import desktop_guard
import geometry_steps
import math_teaching
import teaching_profile
import viewport_guard
import desktop_plan
import server
import suggestion_policy
import visual_notes


class FinalWave(unittest.TestCase):
    def test_model_plan_is_bounded_to_requested_apps(self):
        request = desktop_plan.model_request("Open Notepad then Calculator")
        self.assertEqual(request, ["Notepad", "Calculator"])
        self.assertIsNone(desktop_plan.model_request("Open Notepad then send password abc"))
        good = '[{"name":"open_app","args":{"app":"Notepad"}},{"name":"open_app","args":{"app":"Calculator"}}]'
        self.assertEqual(len(desktop_plan.model_steps(good, request)), 2)
        self.assertIsNone(desktop_plan.model_steps(good.replace("Calculator", "Chrome"), request))
        self.assertIsNone(desktop_plan.model_steps('[{"name":"power","args":{"mode":"sleep"}}]', request))

    def test_geometry_profiles_rebuild_and_speak(self):
        lesson, _ = geometry_steps.solve_lesson("Find the area of a right triangle with legs 3 and 4")
        for level, detail in (("beginner", "guided"), ("advanced", "guided"), ("standard", "brief")):
            adapted = teaching_profile.present(lesson, {"level": level, "detail": detail})
            self.assertNotEqual(adapted["steps"], lesson["steps"])
            self.assertEqual([s["equation"] for s in adapted["steps"]], [s["equation"] for s in lesson["steps"]])
            self.assertEqual(adapted["answer"], lesson["answer"])
            self.assertEqual(math_teaching.validate_lesson(adapted), adapted)
            self.assertIn(adapted["steps"][0]["why"], math_teaching.lesson_text(adapted))

    def test_pending_draft_is_locked_and_expires(self):
        drafts = approval_drafts.DesktopPlanDrafts()
        self.assertFalse(drafts.has_pending())
        drafts.prepare([{"name": "open_app", "args": {"app": "Notepad"}}])
        self.assertTrue(drafts.has_pending())
        drafts.cancel()
        self.assertFalse(drafts.has_pending())

    def test_viewport_lease_stops_and_cannot_restart_by_polling(self):
        backend = Mock()
        backend.start.return_value = True
        backend.rect.return_value = (0, 0, 400, 300)
        with patch.object(viewport_guard, "_make_listener", return_value=backend):
            token = viewport_guard.stamp((123, 456), begin=True)
            self.assertIsNotNone(token)
            viewport_guard.stop()
            self.assertIsNone(viewport_guard.stamp((123, 456)))
            backend.stop.assert_called()

    def test_viewport_revocation_during_start(self):
        backend = Mock()
        backend.start.return_value = True
        allowed = Mock(side_effect=[True, False])
        with patch.object(viewport_guard, "_make_listener", return_value=backend):
            self.assertIsNone(viewport_guard.stamp((123, 456), begin=True, authorized=allowed))
        backend.stop.assert_called_once()

    def test_suggestion_gate_and_linked_save(self):
        import test_lesson_session
        test_lesson_session.LessonIntegration.setUp(self)
        self.app.cfg = {"suggest_next": True}
        self.app.brain.pending = self.app.brain._model_proposal = self.app.brain._focus_pending = None
        self.app._suggestions = suggestion_policy.SuggestionWindow()
        self.app._speech_turn_id = 0
        self.app._speech_schedule_lock = threading.RLock()
        self.app._schedule_explanation = Mock()
        self.app._recall_lock = threading.RLock()
        self.app.history.recall_enabled = True
        self.app.history.remember_note.return_value = True
        self.app.desktop_plan_drafts = approval_drafts.DesktopPlanDrafts()
        self.app.desktop_tasks = Mock()
        self.app.desktop_tasks.status.return_value = {"state": "stopping"}
        self.assertTrue(self.app._suggestion_busy())
        self.app.desktop_tasks.status.return_value = {"state": "idle"}
        self.app.desktop_plan_drafts.prepare([{"name": "open_app", "args": {"app": "Notepad"}}])
        self.assertTrue(self.app._suggestion_busy())
        self.app.desktop_plan_drafts.cancel()
        self.app._reply_turn("Solve 2x+3=11", "chat", threading.Event())
        card_id = next(iter(self.app._response_cards.values()))
        card = visual_notes.get_card(card_id)
        self.assertEqual(card["thread"], "test-thread")
        self.app._suggestions._last_time -= 301
        note_id = "a" * 32
        with patch.object(visual_notes, "save_note", return_value={"id": note_id}):
            self.app.save_visual_note({"card_id": card_id, "remember_lesson": True})
        events = [c.args[0] for c in self.app.bus.push.call_args_list
                  if c.args[0].get("kind") == "saved_note"]
        self.assertEqual(len(events), 1)
        self.assertEqual(events[0]["note_id"], note_id)
        self.assertEqual(events[0]["response_id"], card["response_id"])
        self.app.discard_paper_card(card_id)

    def test_model_endpoint_requires_explicit_request_and_separate_approval(self):
        app = server.App.__new__(server.App)
        app.brain = Mock()
        app.brain.llm.available = True
        app.brain.llm.propose_desktop_apps.return_value = (
            '[{"name":"open_app","args":{"app":"Notepad"}}]')
        app.desktop_plan_drafts = approval_drafts.DesktopPlanDrafts()
        app.desktop_tasks = desktop_guard.DesktopTaskRunner(Mock(), Mock())
        handler = server.Handler.__new__(server.Handler)
        handler.app, handler.path = app, "/api/desktop-plans/propose"
        handler._trusted_local_request = handler._authorized_api = Mock(return_value=True)
        handler._body, handler._json = Mock(return_value={"request": "Open Notepad"}), Mock()
        with patch.object(server.audit, "log"):
            handler.do_POST()
        result = handler._json.call_args.args[0]
        self.assertEqual(result["source"], "model")
        self.assertTrue(app.desktop_plan_drafts.has_pending())
        self.assertEqual(app.desktop_tasks.status()["state"], "idle")
        app.brain.llm.propose_desktop_apps.assert_called_once_with(["Notepad"])
        self.assertEqual(app.desktop_plan_drafts.consume(result["token"]).source, "model")
        handler._body.return_value = {"request": "Open Notepad with password secret"}
        handler.do_POST()
        self.assertEqual(app.brain.llm.propose_desktop_apps.call_count, 1)
