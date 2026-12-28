from __future__ import annotations

import io
import array
import json
import os
import subprocess
import sys
import tempfile
import threading
import time
import types
import unittest
import wave
from pathlib import Path
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "core"))
import voice
import server
import config


class VoiceStopTests(unittest.TestCase):
    def test_speaking_state_and_level_reset_on_end(self) -> None:
        app = server.App.__new__(server.App)
        app.speaker = Mock(cloud_consent=True)
        app.bus, app.push_state = Mock(), Mock()
        app._listening = False
        app._on_speak_start()
        self.assertTrue(app._speaking)
        self.assertTrue(app._cloud_voice_active)
        app.push_state.assert_called_with("speaking")
        app._on_speak_level(0.6)
        self.assertEqual(app._speech_level, 0.6)
        app._on_speak_end()
        self.assertFalse(app._speaking)
        self.assertFalse(app._cloud_voice_active)
        self.assertIsNone(app._speech_level)
        app.push_state.assert_called_with("idle")

    def test_google_transcription_preserves_languages_and_punctuation(self) -> None:
        for language, result in (("tr-TR", "Merhaba, nasılsın?"),
                                 ("en-US", "Hello, how are you?"),
                                 ("tr-TR", "Merhaba, can you help?")):
            with self.subTest(language=language, result=result):
                recognizer = Mock()
                recognizer.recognize_google.return_value = "  " + result + "  "
                listener = voice.Listener.__new__(voice.Listener)
                listener.recognizer = recognizer
                fake_sr = types.SimpleNamespace(AudioFile=lambda source: source)
                with patch.object(voice, "sr", fake_sr), patch.object(voice, "SPEECH_RECOGNITION_AVAILABLE", True):
                    self.assertEqual(listener.transcribe(b"synthetic", language), result)
                self.assertEqual(recognizer.recognize_google.call_args.kwargs["language"], language)

    def test_chat_and_companion_use_same_speaker(self) -> None:
        app = server.App.__new__(server.App)
        app._visual_turn = threading.local()
        app._visual_annotations_lock = threading.Lock()
        app._visual_annotations = {}
        app._paper_lock = threading.Lock()
        app._paper_answers = {}
        app._voice_turn_guard = threading.Lock()
        app.bus, app.history, app.brain = Mock(), Mock(), Mock()
        app.speaker = voice.Speaker.__new__(voice.Speaker)
        app.speaker.update(voice="en-US-EmmaMultilingualNeural", rate="+10%", volume=0.5)
        app.push_state = Mock()
        app.brain.handle.return_value = "A reply."
        with patch.object(app.speaker, "say") as say:
            for source in ("chat", "companion"):
                app._reply_turn("Hello", source, threading.Event())
                self.assertEqual((app.speaker.voice, app.speaker.rate, app.speaker.volume),
                                 ("en-US-EmmaMultilingualNeural", "+10%", 0.5))
            self.assertEqual(say.call_count, 2)
            for call in say.call_args_list:
                self.assertEqual(call.args, ("A reply.",))

    @patch.dict(os.environ, {"HELPIE_NO_VOICE": "0"})
    def test_cancelled_synthesis_never_plays_or_highlights(self) -> None:
        entered, finish = threading.Event(), threading.Event()
        pygame_stub = types.ModuleType("pygame")
        pygame_stub.mixer = Mock()
        pygame_stub.mixer.get_init.return_value = True
        with patch.dict(sys.modules, {"pygame": pygame_stub}), tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "synthetic.mp3"
            path.write_bytes(b"synthetic")
            speaker = voice.Speaker(cloud_consent=True)
            piece = Mock()
            def synth(_text):
                entered.set()
                finish.wait(3)
                return str(path)
            try:
                with patch.object(speaker, "_synth", side_effect=synth), \
                     patch.object(speaker, "_play_file") as play, patch.object(speaker, "_speak_local") as local:
                    speaker.say("First.", on_piece=piece)
                    self.assertTrue(entered.wait(2))
                    speaker.stop()
                    finish.set()
                    speaker.wait_idle(3)
                    play.assert_not_called()
                    local.assert_not_called()
                    piece.assert_not_called()
                    self.assertFalse(path.exists())
            finally:
                finish.set()
                speaker.close()
                speaker._worker.join(3)

    def test_empty_and_failed_recognition_do_not_start_reply_or_dictation(self) -> None:
        for failure in (False, True):
            with self.subTest(failure=failure):
                app = server.App.__new__(server.App)
                app._no_voice = False
                app.cfg = {"cloud_speech_consent": True, "language": "tr-TR"}
                app._listen_lock = threading.Lock()
                app._closing = False
                app.bus, app.push_state, app.listener, app.brain, app.reply = Mock(), Mock(), Mock(), Mock(), Mock()
                app.listener.listen.return_value = b"synthetic"
                if failure:
                    app.listener.transcribe.side_effect = RuntimeError("secret-key")
                else:
                    app.listener.transcribe.return_value = ""
                app.listen("dictation")
                app.brain.dictation.insert.assert_not_called()
                app.reply.assert_not_called()
                self.assertNotIn("secret-key", str(app.bus.push.call_args_list))

    def test_multilingual_transcription_sends_one_clip_to_groq_without_fixed_language(self) -> None:
        listener = voice.Listener.__new__(voice.Listener)
        response = Mock(status_code=200)
        response.json.return_value = {"text": "  ekrandaki question  nedir  "}
        requests = types.SimpleNamespace(post=Mock(return_value=response))
        with patch.dict(sys.modules, {"requests": requests}):
            result = listener.transcribe_multilingual(b"synthetic wav", "test-key")
        self.assertEqual(result, "ekrandaki question nedir")
        call = requests.post.call_args
        self.assertEqual(call.args[0], "https://api.groq.com/openai/v1/audio/transcriptions")
        self.assertEqual(call.kwargs["data"]["model"], "whisper-large-v3")
        self.assertNotIn("language", call.kwargs["data"])
        self.assertFalse(call.kwargs["allow_redirects"])

    def test_multilingual_mode_requires_separate_groq_consent_before_listening(self) -> None:
        app = server.App.__new__(server.App)
        app._no_voice = False
        app.cfg = {"language": "groq-auto", "cloud_speech_consent": True,
                   "groq_speech_consent": False, "groq_speech_key": "test-key"}
        app.listener = Mock()
        app.bus = Mock()
        app.push_state = Mock()
        app.listen("manual")
        app.listener.listen.assert_not_called()
        app.listener.transcribe_multilingual.assert_not_called()

    def test_revoking_groq_consent_during_recording_blocks_transfer(self) -> None:
        app = server.App.__new__(server.App)
        app._no_voice = False
        app.cfg = {"language": "groq-auto", "groq_speech_consent": True,
                   "groq_speech_key": "test-key"}
        app._listen_lock = threading.Lock()
        app._closing = False
        app.bus = Mock()
        app.push_state = Mock()
        app.listener = Mock()
        def synthetic_recording(**_kwargs):
            app.cfg["groq_speech_consent"] = False
            return b"synthetic wav"
        app.listener.listen.side_effect = synthetic_recording
        app.listen("manual")
        app.listener.transcribe_multilingual.assert_not_called()

    def test_public_settings_do_not_expose_speech_credentials(self) -> None:
        app = server.App.__new__(server.App)
        app.cfg = {"groq_speech_key": "test-key", "groq_speech_key_enc": "encrypted-value"}
        with patch.object(server.autostart, "enabled", return_value=False), \
             patch.object(server.actions, "weather", return_value=""):
            public = app.public_cfg()
        self.assertTrue(public["has_groq_speech_key"])
        self.assertNotIn("groq_speech_key", public)
        self.assertNotIn("groq_speech_key_enc", public)

    def test_groq_speech_key_is_encrypted_on_disk(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            settings = Path(directory) / "settings.json"
            protector = types.SimpleNamespace(protect=lambda value: "protected:" + value)
            with patch.object(config, "DATA_DIR", Path(directory)), \
                 patch.object(config, "SETTINGS_PATH", settings), patch.object(config, "dpapi", protector):
                config.save({"groq_speech_key": "sample-key"})
            data = json.loads(settings.read_text(encoding="utf-8"))
        self.assertNotIn("groq_speech_key", data)
        self.assertEqual(data["groq_speech_key_enc"], "protected:sample-key")

    def test_failed_multilingual_request_does_not_fall_back_to_google(self) -> None:
        listener = voice.Listener.__new__(voice.Listener)
        requests = types.SimpleNamespace(post=Mock(return_value=Mock(status_code=401)))
        listener.recognizer = Mock()
        with patch.dict(sys.modules, {"requests": requests}):
            with self.assertRaises(RuntimeError):
                listener.transcribe_multilingual(b"synthetic wav", "invalid-key")
        listener.recognizer.recognize_google.assert_not_called()

    def test_voice_detection_keeps_initial_speech_frames(self) -> None:
        stream = Mock()
        stream.read.side_effect = [b"ambient"] * 12 + [b"first", b"second", OSError("end")]
        audio = Mock()
        audio.get_wav_data.return_value = b"wav"
        listener = voice.Listener.__new__(voice.Listener)
        listener._open = Mock(return_value=(Mock(), stream))
        listener._rms = lambda data: 100 if data == b"ambient" else 1000
        with patch.object(voice, "sr", types.SimpleNamespace(AudioData=Mock(return_value=audio))) as recognition:
            self.assertEqual(listener.listen(), b"wav")
        self.assertEqual(recognition.AudioData.call_args.args[0], b"firstsecond")

    def test_bootstrap_uses_stdlib_even_with_stale_legacy_module(self) -> None:
        root = Path(__file__).resolve().parents[1]
        with tempfile.TemporaryDirectory() as tmp:
            staged = Path(tmp)
            (staged / "helpie.py").write_bytes((root / "helpie.py").read_bytes())
            core = staged / "core"
            core.mkdir()
            (core / "secrets.py").write_text("raise RuntimeError('stale shadow loaded')\n", encoding="utf-8")
            for name in ("config", "shell", "updater"):
                (core / f"{name}.py").write_text("", encoding="utf-8")
            (core / "server.py").write_text("class App: pass\ndef free_port(): pass\ndef serve(): pass\n", encoding="utf-8")
            script = ("import runpy,sys; runpy.run_path(sys.argv[1],run_name='helpie_boot_test'); "
                      "import secrets; assert callable(secrets.token_hex)")
            result = subprocess.run([sys.executable, "-c", script, str(staged / "helpie.py")],
                                    cwd=str(staged), capture_output=True, text=True, timeout=15)
            self.assertEqual(result.returncode, 0, result.stderr)

    @unittest.skipUnless(os.name == "nt", "Windows DPAPI required")
    def test_dpapi_still_protects_and_unprotects_data(self) -> None:
        sample = "helpie voice test value"
        protected = config.protect_secret(sample)
        self.assertNotEqual(protected, sample)
        self.assertEqual(config.unprotect_secret(protected), sample)

    def test_speech_failure_is_visible_without_exposing_provider_detail(self) -> None:
        app = server.App.__new__(server.App)
        app.bus = Mock()
        message = "The selected online voice is unavailable. Using the default Windows voice instead."
        app._on_speak_error(message)
        self.assertEqual(app._speech_error, message)
        self.assertGreater(app._speech_error_until, server.time.monotonic())
        app.bus.push.assert_called_once_with({"type": "error", "kind": "speech", "text": message})

    def test_stdlib_secrets_and_dpapi_do_not_shadow_each_other(self) -> None:
        root = Path(__file__).resolve().parents[1]
        script = (
            "import sys, importlib.util; sys.path.insert(0, sys.argv[1]); "
            "import config, secrets; "
            "assert callable(secrets.token_hex) and config.dpapi.__name__ == 'dpapi_secrets'; "
            "spec=importlib.util.find_spec('edge_tts'); "
            "exec('if spec is not None:\\n from edge_tts.drm import DRM\\n assert len(DRM.generate_muid()) == 32')"
        )
        env = dict(os.environ)
        result = subprocess.run([sys.executable, "-c", script, str(root / "core")],
                                cwd=str(root), env=env, capture_output=True, text=True, timeout=15)
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_online_voice_switch_requires_boolean_and_saves_preference(self) -> None:
        handler = server.Handler.__new__(server.Handler)
        handler.app = Mock()
        handler.path = "/api/voice/output"
        handler._trusted_local_request = Mock(return_value=True)
        handler._authorized_api = Mock(return_value=True)
        handler._body = Mock(return_value={"cloud_tts_consent": True})
        handler._json = Mock()
        with patch.object(server.audit, "log"):
            handler.do_POST()
        handler.app.update_settings.assert_called_once_with({"cloud_tts_consent": True}, broadcast=False)
        handler._json.assert_called_once_with({"cloud_tts_consent": True})
        handler._body.return_value = {"cloud_tts_consent": "false"}
        handler.app.update_settings.reset_mock()
        handler.do_POST()
        handler.app.update_settings.assert_not_called()
        self.assertEqual(handler._json.call_args.args[1], 400)

    def test_playback_levels_follow_only_mocked_output_audio(self) -> None:
        pygame_stub = types.ModuleType("pygame")
        pygame_stub.mixer = Mock()
        pygame_stub.mixer.get_init.return_value = (8000, -16, 1)
        pygame_stub.mixer.Sound.return_value.get_raw.return_value = array.array("h", [0] * 400 + [8192] * 400).tobytes()
        pygame_stub.mixer.music.get_busy.side_effect = [True, True, False]
        pygame_stub.mixer.music.get_pos.side_effect = [0, 50]
        levels = []
        speaker = voice.Speaker.__new__(voice.Speaker)
        speaker._stop = threading.Event()
        speaker._speech_lock = threading.Lock()
        speaker.volume = 1.0
        speaker.on_level = levels.append
        with patch.dict(sys.modules, {"pygame": pygame_stub}), patch.object(voice.time, "sleep"):
            self.assertTrue(speaker._play_file("mock.mp3", threading.Event()))
        self.assertEqual(levels, [0.0, 1.0, None])

    def test_stop_during_slow_audio_load_prevents_playback(self) -> None:
        entered, finish = threading.Event(), threading.Event()
        pygame_stub = types.ModuleType("pygame")
        pygame_stub.mixer = Mock()
        pygame_stub.mixer.get_init.return_value = (8000, -16, 1)
        pygame_stub.mixer.Sound.return_value.get_raw.return_value = b""
        def load(_path):
            entered.set()
            finish.wait(3)
        pygame_stub.mixer.music.load.side_effect = load
        with patch.dict(sys.modules, {"pygame": pygame_stub}):
            speaker = voice.Speaker()
            result = []
            worker = threading.Thread(target=lambda: result.append(speaker._play_file("synthetic", speaker._speech_cancel)))
            worker.start()
            try:
                self.assertTrue(entered.wait(2))
                speaker.stop()
            finally:
                finish.set()
                worker.join(3)
                speaker.close()
                speaker._worker.join(3)
            self.assertEqual(result, [False])
            pygame_stub.mixer.music.play.assert_not_called()

    def test_voice_selection_endpoint_updates_shared_speaker_settings(self) -> None:
        app = Mock()
        handler = server.Handler.__new__(server.Handler)
        handler.app = app
        handler.path = "/api/voice/select"
        handler._trusted_local_request = Mock(return_value=True)
        handler._authorized_api = Mock(return_value=True)
        handler._body = Mock(return_value={"voice": "en-US-EmmaMultilingualNeural"})
        handler._json = Mock()
        with patch.object(server.audit, "log"):
            handler.do_POST()
        app.update_settings.assert_called_once_with({"voice": "en-US-EmmaMultilingualNeural"}, broadcast=False)
        handler._json.assert_called_once_with({"voice": "en-US-EmmaMultilingualNeural"})

    def test_online_synthesis_uses_updated_voice(self) -> None:
        speaker = voice.Speaker.__new__(voice.Speaker)
        speaker.voice = "en-US-AriaNeural"
        speaker.rate = "+0%"
        speaker.volume = 1.0
        speaker.cloud_consent = True
        edge = types.ModuleType("edge_tts")
        edge.Communicate = Mock()
        with patch.dict(sys.modules, {"edge_tts": edge}), patch.object(voice.asyncio, "run"):
            speaker.update(voice="en-US-EmmaMultilingualNeural")
            self.assertIsNotNone(speaker._synth("Example"))
        edge.Communicate.assert_called_once_with("Example", "en-US-EmmaMultilingualNeural", rate="+0%")

    @patch.dict(os.environ, {"HELPIE_NO_VOICE": "0"})
    def test_online_voice_failure_reports_local_fallback(self) -> None:
        pygame_stub = types.ModuleType("pygame")
        pygame_stub.mixer = Mock()
        pygame_stub.mixer.get_init.return_value = True
        errors = Mock()
        with patch.dict(sys.modules, {"pygame": pygame_stub}):
            speaker = voice.Speaker(cloud_consent=True, on_error=errors)
            try:
                with patch.object(speaker, "_synth", return_value=None), \
                     patch.object(speaker, "_speak_local", return_value=True) as local:
                    speaker.say("Example")
                    speaker.wait_idle(3)
                    local.assert_called_once()
                    self.assertIn("default Windows voice", errors.call_args.args[0])
            finally:
                speaker.close()
                speaker._worker.join(3)

    def test_transcribe_decodes_wav_and_preserves_rate(self) -> None:
        pcm = b"\x01\x00\x02\x00" * 30
        for rate in (16000, 44100):
            with self.subTest(rate=rate):
                buf = io.BytesIO()
                with wave.open(buf, "wb") as out:
                    out.setnchannels(1)
                    out.setsampwidth(2)
                    out.setframerate(rate)
                    out.writeframes(pcm)
                audio = object()
                recognizer = Mock()
                recognizer.record.return_value = audio
                recognizer.recognize_google.return_value = " hello  world "
                def record(source):
                    with wave.open(source, "rb") as wav:
                        self.assertEqual(wav.getframerate(), rate)
                        self.assertEqual(wav.readframes(wav.getnframes()), pcm)
                    return audio
                recognizer.record.side_effect = record
                fake_sr = types.SimpleNamespace(AudioFile=lambda source: source)
                listener = voice.Listener.__new__(voice.Listener)
                listener.recognizer = recognizer
                with patch.object(voice, "sr", fake_sr), patch.object(voice, "SPEECH_RECOGNITION_AVAILABLE", True):
                    self.assertEqual(listener.transcribe(buf.getvalue(), "tr-TR"), "hello world")
                recognizer.recognize_google.assert_called_once_with(audio, language="tr-TR")

    def test_release_submits_but_cancel_discards_audio(self) -> None:
        class FakeAudio:
            def __init__(self, data, rate, width):
                self.data = data
            def get_wav_data(self):
                return self.data
        for cancel_turn in (False, True):
            with self.subTest(cancel=cancel_turn):
                release, cancel = threading.Event(), threading.Event()
                stream = Mock()
                def read(*_args, **_kwargs):
                    (cancel if cancel_turn else release).set()
                    return b"\x01\x00" * 640
                stream.read.side_effect = read
                listener = voice.Listener.__new__(voice.Listener)
                listener._open = Mock(return_value=(Mock(), stream))
                with patch.object(voice, "sr", types.SimpleNamespace(AudioData=FakeAudio)):
                    result = listener.listen(stop_event=release, cancel_event=cancel)
                self.assertEqual(result is None, cancel_turn)
                stream.close.assert_called_once()

    def test_cancel_ends_ordinary_listening_without_returning_audio(self) -> None:
        cancel = threading.Event()
        stream = Mock()
        reads = [0]
        def read(*_args, **_kwargs):
            reads[0] += 1
            if reads[0] >= 15:
                cancel.set()
            return b"\xff\x7f" * 640
        stream.read.side_effect = read
        listener = voice.Listener.__new__(voice.Listener)
        listener._open = Mock(return_value=(Mock(), stream))
        self.assertIsNone(listener.listen(cancel_event=cancel))
        stream.close.assert_called_once()

    @patch.dict(os.environ, {"HELPIE_NO_VOICE": "0"})
    def test_stop_during_synthesis_prevents_fallback_and_allows_next_turn(self) -> None:
        entered, finish, played = threading.Event(), threading.Event(), threading.Event()
        pygame_stub = types.ModuleType("pygame")
        pygame_stub.mixer = Mock()
        pygame_stub.mixer.get_init.return_value = True
        modules = patch.dict(sys.modules, {"pygame": pygame_stub})
        modules.start()
        self.addCleanup(modules.stop)
        speaker = voice.Speaker(cloud_consent=True)
        def synth(_text):
            entered.set()
            finish.wait(3)
            return None
        try:
            with patch.object(speaker, "_synth", side_effect=synth), \
                 patch.object(speaker, "_speak_local", side_effect=lambda *_: played.set() or True) as local:
                speaker.say("First.")
                self.assertTrue(entered.wait(2))
                speaker.stop()
                finish.set()
                speaker.wait_idle(3)
                local.assert_not_called()
                speaker.cloud_consent = False
                speaker.say("Second.")
                self.assertTrue(played.wait(2))
                speaker.wait_idle(3)
                self.assertEqual(local.call_count, 1)
        finally:
            finish.set()
            speaker.close()
            speaker._worker.join(3)

    def test_local_speech_is_purged_when_cancelled(self) -> None:
        cancel = threading.Event()
        sapi = Mock()
        sapi.WaitUntilDone.side_effect = lambda _ms: cancel.set() or False
        comtypes = types.ModuleType("comtypes")
        comtypes.CoInitialize = Mock()
        comtypes.CoUninitialize = Mock()
        client = types.ModuleType("comtypes.client")
        client.CreateObject = Mock(return_value=sapi)
        speaker = voice.Speaker.__new__(voice.Speaker)
        speaker.volume = 0.9
        speaker.rate = "+0%"
        speaker._stop = threading.Event()
        speaker._speech_lock = threading.RLock()
        with patch.object(voice.os, "name", "nt"), \
             patch.dict(sys.modules, {"comtypes": comtypes, "comtypes.client": client}):
            self.assertFalse(speaker._speak_local("Example", cancel))
        self.assertEqual(sapi.Speak.call_args_list[0].args, ("Example", 1))
        self.assertEqual(sapi.Speak.call_args_list[1].args, ("", 3))
        comtypes.CoUninitialize.assert_called_once()

    def test_stop_during_local_voice_initialization_prevents_speak(self) -> None:
        entered, finish = threading.Event(), threading.Event()
        pygame_stub = types.ModuleType("pygame")
        pygame_stub.mixer = Mock()
        pygame_stub.mixer.get_init.return_value = True
        comtypes = types.ModuleType("comtypes")
        comtypes.CoInitialize, comtypes.CoUninitialize = Mock(), Mock()
        client = types.ModuleType("comtypes.client")
        sapi = Mock()
        def create(_name):
            entered.set()
            finish.wait(3)
            return sapi
        client.CreateObject = Mock(side_effect=create)
        with patch.dict(sys.modules, {"pygame": pygame_stub, "comtypes": comtypes, "comtypes.client": client}):
            speaker = voice.Speaker()
            result = []
            with patch.object(voice.os, "name", "nt"):
                worker = threading.Thread(target=lambda: result.append(speaker._speak_local("Example", speaker._speech_cancel)))
                worker.start()
                try:
                    self.assertTrue(entered.wait(2))
                    speaker.stop()
                finally:
                    finish.set()
                    worker.join(3)
            speaker.close()
            speaker._worker.join(3)
            self.assertEqual(result, [False])
            sapi.Speak.assert_not_called()

    def test_stop_after_dequeue_prevents_speaking_state(self) -> None:
        pygame_stub = types.ModuleType("pygame")
        pygame_stub.mixer = Mock()
        pygame_stub.mixer.get_init.return_value = True
        started, ended = Mock(), Mock()
        with patch.dict(sys.modules, {"pygame": pygame_stub}):
            speaker = voice.Speaker(on_start=started, on_end=ended)
            try:
                with patch.object(speaker, "_speak_local") as local, speaker._speech_lock:
                    speaker._queue.put(("Example", None, speaker._speech_cancel))
                    deadline = time.monotonic() + 2
                    while not speaker._queue.empty() and time.monotonic() < deadline:
                        time.sleep(0.005)
                    self.assertTrue(speaker._queue.empty())
                    speaker.stop()
                speaker.wait_idle(3)
                started.assert_not_called()
                ended.assert_not_called()
                local.assert_not_called()
            finally:
                speaker.close()
                speaker._worker.join(3)

    @patch.dict(os.environ, {"HELPIE_NO_VOICE": "0"})
    def test_callback_failure_does_not_strand_queue_or_worker(self) -> None:
        pygame_stub = types.ModuleType("pygame")
        pygame_stub.mixer = Mock()
        pygame_stub.mixer.get_init.return_value = True
        started = Mock(side_effect=[RuntimeError("synthetic"), None])
        ended = Mock(side_effect=RuntimeError("synthetic"))
        errors = Mock(side_effect=RuntimeError("synthetic"))
        played = threading.Event()
        with patch.dict(sys.modules, {"pygame": pygame_stub}):
            speaker = voice.Speaker(on_start=started, on_end=ended, on_error=errors)
            try:
                with patch.object(speaker, "_speak_local", side_effect=lambda *_: played.set() or True):
                    speaker.say("First.")
                    speaker.wait_idle(3)
                    speaker.say("Second.")
                    self.assertTrue(played.wait(2))
                    speaker.wait_idle(3)
                self.assertEqual(speaker._queue.unfinished_tasks, 0)
                self.assertTrue(speaker._worker.is_alive())
                self.assertEqual(started.call_count, 2)
                errors.assert_called()
            finally:
                speaker.close()
                speaker._worker.join(3)

    def test_cancel_while_transcribing_discards_result(self) -> None:
        app = server.App.__new__(server.App)
        app._no_voice = False
        app.cfg = {"cloud_speech_consent": True, "language": "tr-TR"}
        app._listen_lock = threading.Lock()
        app._voice_turn_guard = threading.Lock()
        app._push_to_talk_stop = threading.Event()
        app._push_to_talk_stop.set()
        app._closing = False
        app._voice_level = 0.0
        app.bus = Mock()
        app.push_state = Mock()
        app.speaker = Mock()
        app.listener = Mock()
        app.listener.listen.return_value = b"audio"
        entered, finish = threading.Event(), threading.Event()
        def transcribe(*_args):
            entered.set()
            finish.wait(3)
            return "do something"
        app.listener.transcribe.side_effect = transcribe
        app.reply = Mock()
        cancel = threading.Event()
        app._voice_cancel = cancel
        worker = threading.Thread(target=app.listen, args=("chat", cancel))
        worker.start()
        try:
            self.assertTrue(entered.wait(2))
            app.cancel_voice()
        finally:
            finish.set()
            worker.join(3)
        self.assertFalse(worker.is_alive())
        app.reply.assert_not_called()
        app.speaker.stop.assert_called_once()

    def test_stop_marks_all_active_turns_cancelled(self) -> None:
        app = server.App.__new__(server.App)
        app._turns_lock = threading.Lock()
        first, second = threading.Event(), threading.Event()
        app._active_turns = {first, second}
        app.cancel_turns()
        self.assertTrue(first.is_set())
        self.assertTrue(second.is_set())

    def test_stop_endpoint_requests_capture_shutdown(self) -> None:
        app = Mock()
        app._live_capture_lock = threading.Lock()
        handler = server.Handler.__new__(server.Handler)
        handler.app = app
        handler.path = "/api/stop"
        handler._trusted_local_request = Mock(return_value=True)
        handler._authorized_api = Mock(return_value=True)
        handler._body = Mock(return_value={})
        handler._json = Mock()
        shell = types.ModuleType("shell")
        shell.request = Mock(return_value=True)
        shell.stop_live_capture = Mock()
        with patch.dict(sys.modules, {"shell": shell}):
            handler.do_POST()
        app.cancel_turns.assert_called_once()
        app.cancel_voice.assert_called_once()
        app.recycle_broker.cancel.assert_called_once()
        shell.request.assert_called_once_with("hide-overlay")
        shell.stop_live_capture.assert_called_once()
        handler._json.assert_called_once_with({"ok": True})


if __name__ == "__main__":
    unittest.main()
