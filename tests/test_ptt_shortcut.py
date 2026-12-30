from __future__ import annotations

from pathlib import Path
import sys
import threading
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "core"))
from ptt_shortcut import PushToTalkGate, DoubleControlTap


class PushToTalkGateTests(unittest.TestCase):
    def test_double_control_opens_once_without_interfering_with_chords(self):
        now = [0.0]
        taps = DoubleControlTap(lambda: now[0])
        def tap():
            self.assertFalse(taps.event("ctrl", "down"))
            now[0] += .1
            return taps.event("ctrl", "up")
        self.assertFalse(tap())
        now[0] += .1
        self.assertTrue(tap())
        self.assertFalse(tap())
        taps.event("h", "down")
        now[0] += .1
        self.assertFalse(tap())
        now[0] += 1
        self.assertFalse(tap())

    def test_selection_tracks_suppressed_ctrl_h_and_release(self):
        gate = PushToTalkGate(hold_h=True)
        gate.set_ready(True)
        gate.event("ctrl", "down")
        gate.event("h", "down")
        gate.h_since -= .5
        gate.set_ready(True)
        self.assertTrue(gate.selection_held())
        gate.event("h", "up")
        self.assertFalse(gate.selection_held())

    def test_ctrl_h_tap_only_opens(self):
        gate = PushToTalkGate(hold_h=True)
        gate.event("left ctrl", "down")
        self.assertFalse(gate.event("h", "down"))
        self.assertFalse(gate.event("h", "up"))
        gate.set_ready(True)
        self.assertEqual(gate.actions.get_nowait()[0], "summon")
        self.assertTrue(gate.actions.empty())

    def test_ctrl_h_hold_waits_for_companion_and_stops_on_release(self):
        for key in ("ctrl", "h"):
            gate = PushToTalkGate(hold_h=True)
            gate.event("ctrl", "down")
            gate.event("h", "down")
            gate.event("h", "down")
            self.assertEqual(gate.actions.get_nowait()[0], "summon")
            gate.h_since -= .5
            gate.set_ready(False)
            self.assertTrue(gate.actions.empty())
            gate.set_ready(True)
            gate.set_ready(True)
            action, token = gate.actions.get_nowait()
            self.assertEqual(action, "start")
            gate.event(key, "up")
            self.assertFalse(gate.current(token))
            self.assertEqual(gate.actions.get_nowait()[0], "stop")
            self.assertTrue(gate.actions.empty())

    def test_shortcut_requires_active_companion(self):
        gate = PushToTalkGate()
        self.assertTrue(gate.event("space", "down"))
        gate.event("left ctrl", "down")
        gate.event("left alt", "down")
        self.assertTrue(gate.event("space", "down"))
        self.assertTrue(gate.actions.empty())

    def test_altgr_with_synthetic_ctrl_passes_space(self):
        for alt in ("right alt", "alt gr"):
            with self.subTest(alt=alt):
                gate = PushToTalkGate()
                gate.set_ready(True)
                gate.event("left ctrl", "down")
                gate.event(alt, "down")
                self.assertTrue(gate.event("space", "down"))
                self.assertTrue(gate.event("space", "up"))
                self.assertTrue(gate.actions.empty())

    def test_release_any_member_stops_and_repeats_stay_consumed(self):
        for first in ("ctrl", "alt", "space"):
            with self.subTest(first=first):
                gate = PushToTalkGate()
                gate.set_ready(True)
                gate.event("ctrl", "down")
                gate.event("alt", "down")
                self.assertFalse(gate.event("space", "down"))
                action, token = gate.actions.get()
                self.assertEqual(action, "start")
                self.assertTrue(gate.current(token))
                gate.event(first, "up")
                self.assertFalse(gate.current(token))
                self.assertEqual(gate.actions.get(), ("stop", None))
                if first != "space":
                    self.assertFalse(gate.event("space", "down"))
                    self.assertFalse(gate.event("space", "up"))
                gate.event("ctrl", "up")
                gate.event("alt", "up")
                self.assertTrue(gate.event("space", "down"))

    def test_delayed_start_is_invalid_after_release_or_companion_close(self):
        for close in (False, True):
            gate = PushToTalkGate()
            gate.set_ready(True)
            for key in ("ctrl", "alt", "space"):
                gate.event(key, "down")
            _, token = gate.actions.get()
            if close:
                gate.set_ready(False)
            else:
                gate.event("ctrl", "up")
            self.assertFalse(gate.current(token))
            self.assertEqual(gate.actions.get(), ("stop", None))

    def test_release_during_startup_does_not_listen(self):
        import server
        app = server.App.__new__(server.App)
        app._push_to_talk_guard = threading.Lock()
        app._push_to_talk_stop = threading.Event()
        app._push_to_talk_stop.set()
        app._listen_lock = threading.Lock()
        app.listen_async = Mock()
        held = [True]
        with patch.object(server.audit, "log", side_effect=lambda *_a, **_kw: held.__setitem__(0, False)):
            app.start_push_to_talk(lambda: held[0])
        app.listen_async.assert_not_called()
        self.assertTrue(app._push_to_talk_stop.is_set())
