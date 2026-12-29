from __future__ import annotations

import queue
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "core"))
import voice
import server
from ptt_shortcut import PushToTalkGate


class VoiceLocaleTests(unittest.TestCase):
    def test_voice_locale(self):
        with tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parents[1]):
            self.assertEqual(voice.choose_locale("ekranıma bak please", "en-US"), "tr-TR")

    def test_release_at_349_ms_does_not_start(self):
        with patch("ptt_shortcut.time.monotonic", return_value=0) as clock:
            gate = PushToTalkGate(hold_h=True)
            gate.set_ready(True)
            gate.event("ctrl", "down")
            gate.event("h", "down")
            self.assertEqual(gate.actions.get_nowait(), ("summon", None))
            clock.return_value = .349
            gate.event("h", "up")
            clock.return_value = .5
            gate.set_ready(True)
            with self.assertRaises(queue.Empty):
                gate.actions.get_nowait()

    def test_ready_hold_and_key_repeat_start_once(self):
        with patch("ptt_shortcut.time.monotonic", return_value=0) as clock:
            gate = PushToTalkGate(hold_h=True)
            gate.set_ready(True)
            gate.event("ctrl", "down")
            gate.event("h", "down")
            self.assertEqual(gate.actions.get_nowait(), ("summon", None))
            clock.return_value = .350
            gate.event("h", "down")
            gate.event("h", "down")
            gate.set_ready(True)
            self.assertEqual(gate.actions.get_nowait()[0], "start")
            self.assertTrue(gate.actions.empty())

    def test_locale_counts_tokens_and_preserves_ties(self):
        for text, preferred, expected in (
            ("please look at my screen", "tr-TR", "en-US"),
            ("lütfen ekranımı göster", "en-US", "tr-TR"),
            ("hello merhaba", "tr-TR", "tr-TR"),
            ("please look at my screen", "en-GB", "en-GB"),
            ("nasılsın bugün", "en-US", "tr-TR"),
            ("123 !", "en-US", "en-US"),
        ):
            with self.subTest(text=text):
                self.assertEqual(voice.choose_locale(text, preferred), expected)

    def test_ready_after_hold_and_release_cannot_start(self):
        with patch("ptt_shortcut.time.monotonic", return_value=0) as clock:
            gate = PushToTalkGate(hold_h=True)
            gate.event("ctrl", "down")
            gate.event("h", "down")
            gate.actions.get_nowait()
            clock.return_value = .4
            gate.event("h", "up")
            gate.set_ready(True)
            self.assertTrue(gate.actions.empty())

    def test_transcription_is_single_and_fallback_preserves_voice(self):
        for configured in ("en-US-GuyNeural", ""):
            with self.subTest(configured=configured):
                app = server.App.__new__(server.App)
                app._no_voice = app._closing = False
                app.cfg = {"cloud_speech_consent": True, "language": "en-US", "voice": configured}
                app._listen_lock = threading.Lock()
                app.bus, app.speaker, app.push_state, app.reply = Mock(), Mock(), Mock(), Mock()
                app.listener = Mock()
                app.listener.listen.return_value = b"synthetic"
                app.listener.transcribe.return_value = "ekranıma bak please"
                app.listen("chat")
                app.listener.transcribe.assert_called_once_with(b"synthetic", "en-US")
                app.listener.transcribe_multilingual.assert_not_called()
                app.reply.assert_called_once()
                if configured:
                    app.speaker.update.assert_not_called()
                else:
                    app.speaker.update.assert_called_once_with(voice="tr-TR-EmelNeural")

    def test_microphones_only_enumerated_on_request(self):
        handler = server.Handler.__new__(server.Handler)
        handler.app = Mock()
        handler.app.history.current_chat.return_value = {"id": "synthetic"}
        handler._trusted_local_request = Mock(return_value=True)
        handler._authorized_api = Mock(return_value=True)
        handler._json = Mock()
        with patch.object(server, "list_microphones", return_value=[{"index": 2, "name": "Synthetic"}]) as devices:
            handler.path = "/api/init"
            handler.do_GET()
            devices.assert_not_called()
            handler.path = "/api/microphones"
            handler.do_GET()
            devices.assert_called_once_with()
            handler._json.assert_called_with({"mics": [{"index": 2, "name": "Synthetic"}]})
