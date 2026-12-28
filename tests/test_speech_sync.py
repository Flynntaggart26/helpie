from __future__ import annotations

import os
import sys
import threading
import types
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "core"))
import server
import speech_sync
import voice


class SpeechSyncTests(unittest.TestCase):
    def test_early_poll_hides_linked_marks_and_unmatched_fallback_restores(self):
        app = server.App.__new__(server.App)
        app._visual_annotations_lock = threading.RLock()
        app._visual_turn = threading.local()
        app._visual_annotations = {"revision": 0, "items": []}
        app.bus, app.speaker = Mock(), Mock()
        app.speaker.say_segments.return_value = False
        app._on_brain_event({"type": "visual_annotations", "items": [
            {"kind": "underline", "explanation": "Missing phrase."}, {"kind": "circle"}]})
        self.assertEqual(app.current_visual_annotations()["visible_indices"], [1])
        links = app._visual_turn.links
        plan = speech_sync.SpeechPresentation(server._explanation_segments("Other.", links), [])
        app._schedule_explanation("Other.", links, None, plan)
        self.assertEqual(app.current_visual_annotations()["visible_indices"], [0, 1])
        self.assertTrue(plan.snapshot()["done"])

    def test_cross_boundary_link_uses_segment_containing_start(self):
        text = "A sentence. Next sentence. " + "word " * 44 + "last phrase."
        links = [("sentence. Next", 0), ("word last phrase.", 1)]
        segments = server._explanation_segments(text, links)
        self.assertEqual([index for _, indices, _ in segments for index in indices], [0, 1])
        self.assertEqual(segments[0][1], [0])

    def test_advance_rechecks_target_and_renews_stall_deadline(self):
        app = server.App.__new__(server.App)
        app._visual_annotations_lock = threading.RLock()
        app._visual_turn = threading.local()
        app._visual_annotations = {"items": [{}], "revision": 0}
        app._visual_turn.annotation_state = app._visual_annotations
        app.bus, app.speaker = Mock(), Mock()
        app.current_visual_annotations = Mock()
        links = [("Second.", 0)]
        plan = speech_sync.SpeechPresentation(server._explanation_segments("First. Second.", links), [])
        with patch.object(server.time, "monotonic", return_value=10):
            app._schedule_explanation("First. Second.", links, None, plan)
        _, advance, _ = app.speaker.say_segments.call_args.args
        with patch.object(server.time, "monotonic", return_value=100):
            advance(0)
        self.assertEqual(app._visual_annotations["expires_at"], 220)
        app.current_visual_annotations.assert_called_once()

    def test_settings_only_stop_when_online_consent_is_revoked(self):
        speaker = voice.Speaker.__new__(voice.Speaker)
        speaker.cloud_consent = False
        speaker.stop = Mock()
        speaker.update(cloud_consent=False)
        speaker.stop.assert_not_called()
        speaker.update(cloud_consent=True)
        speaker.update(cloud_consent=False)
        speaker.stop.assert_called_once()

    def test_scene_labels_follow_named_segments_and_finish(self):
        segments = server._explanation_segments("First the dorsal fin. Then the eye. Done.", [])
        items = [{"kind": "scene3d", "scene": {"labels": [
            {"text": "dorsal fin"}, {"text": "eye"}, {"text": "body"}]}}]
        cancel = threading.Event()
        plan = speech_sync.SpeechPresentation(segments, items, cancel)
        self.assertFalse(plan.snapshot()["scenes"][0]["visible"])
        self.assertTrue(plan.advance(0))
        self.assertEqual(plan.snapshot()["scenes"][0]["labels"], [0, 2])
        self.assertEqual(plan.snapshot()["scenes"][0]["active"], [0])
        self.assertTrue(plan.advance(1))
        self.assertEqual(plan.snapshot()["scenes"][0]["active"], [1])
        self.assertFalse(plan.advance(0))
        self.assertTrue(plan.finish())
        self.assertEqual(plan.snapshot()["scenes"][0]["labels"], [0, 1, 2])
        self.assertFalse(plan.advance(2))

    def test_label_lists_advance_with_each_spoken_phrase(self):
        items = [{"kind": "scene2d", "scene": {"labels": [
            {"text": "Evaporation"}, {"text": "Condensation"}, {"text": "Precipitation"}]}}]
        segments = server._explanation_segments("Evaporation, condensation and precipitation.", [])
        segments = speech_sync.split_scene_segments(segments, items)
        self.assertEqual([s[0] for s in segments], ["Evaporation,", "condensation", "and precipitation."])
        plan = speech_sync.SpeechPresentation(segments, items)
        for index in range(3):
            plan.advance(index)
            self.assertEqual(plan.snapshot()["scenes"][0]["active"], [index])

    def test_cancelled_and_replaced_callbacks_do_not_change_marks(self):
        app = server.App.__new__(server.App)
        app._visual_annotations_lock = threading.RLock()
        app._visual_turn = threading.local()
        app._visual_annotations = {"items": [{}, {}], "revision": 0, "expires_at": float("inf")}
        app._visual_turn.annotation_state = app._visual_annotations
        app.bus, app.speaker = Mock(), Mock()
        answer = "First. Second."
        links = [("First.", 0), ("Second.", 1)]
        cancel = threading.Event()
        old = speech_sync.SpeechPresentation(server._explanation_segments(answer, links), [], cancel)
        app._schedule_explanation(answer, links, cancel, old)
        _, advance, finish = app.speaker.say_segments.call_args.args
        self.assertEqual(app._visual_annotations["visible_indices"], [])
        advance(0)
        self.assertEqual(app._visual_annotations["visible_indices"], [0])
        app._schedule_explanation("Other.", [], threading.Event())
        cleared = app._visual_annotations
        advance(1)
        finish(1, True)
        self.assertIs(app._visual_annotations, cleared)
        self.assertEqual(cleared["items"], [])
        app.speaker.stop.assert_called_once()

    def test_stop_reveals_paper_and_clears_marks(self):
        app = server.App.__new__(server.App)
        app._visual_annotations_lock = threading.RLock()
        app._visual_turn = threading.local()
        app._visual_annotations = {"items": [{}], "revision": 0}
        app._visual_turn.annotation_state = app._visual_annotations
        app.bus, app.speaker = Mock(), Mock()
        links = [("First.", 0)]
        plan = speech_sync.SpeechPresentation(server._explanation_segments("First.", links), [])
        app._schedule_explanation("First.", links, None, plan)
        _, advance, _ = app.speaker.say_segments.call_args.args
        app.cancel_speech_presentation()
        advance(0)
        self.assertTrue(plan.snapshot()["done"])
        self.assertEqual(app._visual_annotations["items"], [])

    def test_replacement_serializes_stop_and_enqueue(self):
        app = server.App.__new__(server.App)
        app._visual_annotations_lock = threading.RLock()
        app._visual_turn = threading.local()
        app._visual_annotations = {}
        app.bus, app.speaker = Mock(), Mock()
        log = []
        app.speaker.say_segments.side_effect = lambda pieces, *_: log.append(pieces[0]) or True
        def plan(text):
            return speech_sync.SpeechPresentation(server._explanation_segments(text, []), [])
        app._schedule_explanation("Initial.", [], None, plan("Initial."))
        stopping, release, second_attempt = threading.Event(), threading.Event(), threading.Event()
        def stop():
            log.append("stop")
            if not stopping.is_set():
                stopping.set()
                release.wait(3)
        app.speaker.stop.side_effect = stop
        def first():
            app._visual_turn.speech_turn_id = app._begin_speech_turn()
            app._schedule_explanation("First.", [], None, plan("First."))
        def second():
            second_attempt.set()
            app._visual_turn.speech_turn_id = app._begin_speech_turn()
            app._schedule_explanation("Second.", [], None, plan("Second."))
        a, b = threading.Thread(target=first), threading.Thread(target=second)
        a.start()
        try:
            self.assertTrue(stopping.wait(2))
            b.start()
            self.assertTrue(second_attempt.wait(2))
        finally:
            release.set()
            a.join(3)
            if b.ident is not None:
                b.join(3)
        self.assertFalse(a.is_alive() or b.is_alive())
        self.assertEqual(log, ["Initial.", "stop", "First.", "stop", "Second."])

    def test_late_older_turn_cannot_replace_newer_speech(self):
        app = server.App.__new__(server.App)
        app._visual_annotations_lock = threading.RLock()
        app._visual_turn = threading.local()
        app._visual_annotations = {}
        app.bus, app.speaker = Mock(), Mock()
        app.speaker.say_segments.return_value = True
        old = app._begin_speech_turn()
        new = app._begin_speech_turn()
        make = lambda text: speech_sync.SpeechPresentation(server._explanation_segments(text, []), [])
        app._visual_turn.speech_turn_id = new
        current = make("New.")
        app._schedule_explanation("New.", [], None, current)
        app._visual_turn.speech_turn_id = old
        stale = make("Old.")
        app._schedule_explanation("Old.", [], None, stale)
        self.assertTrue(stale.snapshot()["done"])
        self.assertFalse(current.snapshot()["done"])
        app.speaker.stop.assert_not_called()
        app.speaker.say_segments.assert_called_once()

    @patch.dict(os.environ, {"HELPIE_NO_VOICE": "1"})
    def test_silent_mode_shows_everything(self):
        app = server.App.__new__(server.App)
        app._visual_annotations_lock = threading.RLock()
        app._visual_turn = threading.local()
        app._visual_annotations = {"items": [{}], "revision": 0}
        app._visual_turn.annotation_state = app._visual_annotations
        app.bus = Mock()
        app.speaker = voice.Speaker()
        try:
            links = [("First.", 0)]
            plan = speech_sync.SpeechPresentation(server._explanation_segments("First.", links), [])
            app._schedule_explanation("First.", links, None, plan)
            self.assertTrue(plan.snapshot()["done"])
            self.assertEqual(app._visual_annotations["visible_indices"], [0])
        finally:
            app.speaker.close()
            app.speaker._worker.join(2)

    @patch.dict(os.environ, {"HELPIE_NO_VOICE": "0"})
    def test_synthesis_delay_and_playback_start_are_separate(self):
        entered, release, playing = threading.Event(), threading.Event(), threading.Event()
        fake_pygame = types.ModuleType("pygame")
        fake_pygame.mixer = Mock()
        fake_pygame.mixer.get_init.return_value = False
        starts, finishes = [], []
        with patch.dict(sys.modules, {"pygame": fake_pygame}):
            speaker = voice.Speaker(cloud_consent=True)
            def synth(_):
                entered.set()
                release.wait(2)
                return "synthetic-path"
            def play(_path, cancel, on_play):
                playing.set()
                on_play()
                return True
            try:
                with patch.object(speaker, "_synth", side_effect=synth), \
                     patch.object(speaker, "_play_file", side_effect=play), \
                     patch.object(voice.os, "remove"):
                    speaker.say_segments(["First.", "Second."], starts.append,
                                         lambda i, ok: finishes.append((i, ok)))
                    self.assertTrue(entered.wait(2))
                    self.assertEqual(starts, [])
                    release.set()
                    speaker.wait_idle(3)
                    self.assertTrue(playing.is_set())
                    self.assertEqual(starts, [0, 1])
                    self.assertEqual(finishes, [(0, True), (1, True)])
            finally:
                release.set()
                speaker.close()
                speaker._worker.join(2)

    @patch.dict(os.environ, {"HELPIE_NO_VOICE": "0"})
    def test_cancelled_synthesis_never_advances_and_callback_failure_isolated(self):
        entered, release = threading.Event(), threading.Event()
        fake_pygame = types.ModuleType("pygame")
        fake_pygame.mixer = Mock()
        fake_pygame.mixer.get_init.return_value = False
        starts = Mock(side_effect=RuntimeError("synthetic"))
        with patch.dict(sys.modules, {"pygame": fake_pygame}):
            speaker = voice.Speaker(cloud_consent=True)
            def synth(_):
                entered.set()
                release.wait(2)
                return None
            try:
                with patch.object(speaker, "_synth", side_effect=synth), \
                     patch.object(speaker, "_speak_local") as local:
                    speaker.say_segments(["First."], starts)
                    self.assertTrue(entered.wait(2))
                    speaker.stop()
                    release.set()
                    speaker.wait_idle(3)
                    starts.assert_not_called()
                    local.assert_not_called()
                speaker.cloud_consent = False
                def local_play(_text, _cancel, on_play):
                    on_play()
                    return True
                with patch.object(speaker, "_speak_local", side_effect=local_play):
                    speaker.say_segments(["Again."], starts)
                    speaker.wait_idle(3)
                starts.assert_called_once_with(0)
            finally:
                release.set()
                speaker.close()
                speaker._worker.join(2)


if __name__ == "__main__":
    unittest.main()
