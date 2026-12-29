from __future__ import annotations

import os
import io
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "core"))
import llm
import history


class FinalFixTests(unittest.TestCase):
    def test_delete_last_creates_current_and_survivor_is_selected(self):
        with tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parent) as tmp:
            with patch.object(history, "PATH", Path(tmp) / "history.json"):
                store = history.History()
                first = store.new_chat()["id"]
                second = store.new_chat()["id"]
                self.assertTrue(store.delete(second))
                self.assertEqual(store.current, first)
                self.assertTrue(store.delete(first))
                self.assertIsNotNone(store.current)
                self.assertNotEqual(store.current, first)
                self.assertEqual(store.current_chat()["id"], store.current)

    def test_delete_publishes_replacement_snapshot_to_all_windows(self):
        import server
        with tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parent) as tmp:
            with patch.object(history, "PATH", Path(tmp) / "history.json"):
                store = history.History()
                survivor = store.new_chat()["id"]
                store.append("user", "Saved")
                active = store.new_chat()["id"]
                app = Mock()
                app._chat_selection_lock = threading.Lock()
                app.history = store
                app.bus = server.EventBus()
                handler = server.Handler.__new__(server.Handler)
                handler.app = app
                handler.path = "/api/history/delete"
                handler._body = Mock(return_value={"id": active})
                handler._trusted_local_request = Mock(return_value=True)
                handler._authorized_api = Mock(return_value=True)
                handler._json = Mock()
                handler.do_POST()
                selected = [e for e in app.bus.since(0) if e["type"] == "chat_selected"]
                self.assertEqual(selected[0]["chat"]["id"], survivor)
                self.assertEqual(selected[0]["chat"]["messages"][0]["text"], "Saved")
                handler._body.return_value = {"id": survivor}
                handler.do_POST()
                selected = [e for e in app.bus.since(0) if e["type"] == "chat_selected"]
                self.assertEqual(selected[-1]["chat"]["id"], store.current)
                self.assertEqual(selected[-1]["chat"]["messages"], [])

    def test_selection_event_is_a_snapshot(self):
        import server
        with tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parent) as tmp:
            with patch.object(history, "PATH", Path(tmp) / "history.json"):
                store = history.History()
                survivor = store.new_chat()["id"]
                store.append("user", "Saved")
                active = store.new_chat()["id"]
                app = Mock()
                app._chat_selection_lock = threading.Lock()
                app.history = store
                app.bus = server.EventBus()
                handler = server.Handler.__new__(server.Handler)
                handler.app = app
                handler.path = "/api/history/delete"
                handler._body = Mock(return_value={"id": active})
                handler._trusted_local_request = Mock(return_value=True)
                handler._authorized_api = Mock(return_value=True)
                handler._json = Mock()
                handler.do_POST()
                store.append("assistant", "Later", thread=survivor)
                selected = next(e for e in app.bus.since(0) if e["type"] == "chat_selected")
                self.assertEqual(len(selected["chat"]["messages"]), 1)

    def test_launch_environment_excludes_secrets(self):
        process = Mock()
        process.poll.return_value = None
        with patch.dict(os.environ, {"PATH": "test-path", "SystemRoot": "test-root",
                                     "HELPIE_CONTROL_TOKEN": "secret-control",
                                     "OPENAI_API_KEY": "secret-provider",
                                     "OLLAMA_HOST": "0.0.0.0"}, clear=True), \
             patch.object(llm, "_ollama_ready", side_effect=[False, True]), \
             patch.object(llm, "_ollama_executable", return_value=Path("ollama.exe")), \
             patch.object(llm.subprocess, "Popen", return_value=process) as launch:
            llm._ollama_process = None
            self.addCleanup(setattr, llm, "_ollama_process", None)
            self.assertEqual(llm.ensure_local("http://localhost:11434", True), "ready")
            env = launch.call_args.kwargs["env"]
            self.assertEqual(env["OLLAMA_HOST"], "127.0.0.1:11434")
            self.assertEqual(env["PATH"], "test-path")
            self.assertNotIn("HELPIE_CONTROL_TOKEN", env)
            self.assertNotIn("OPENAI_API_KEY", env)

    def test_startup_deadline_includes_first_probe(self):
        def probe(deadline):
            self.assertLessEqual(deadline - time.monotonic(), 0.1)
            time.sleep(0.03)
            return False
        with patch.object(llm, "_OLLAMA_START_TIMEOUT", 0.05), \
             patch.object(llm, "_ollama_ready", side_effect=probe), \
             patch.object(llm, "_ollama_executable", return_value=None):
            self.assertEqual(llm.ensure_local("http://localhost:11434", True), "not_installed")

    def test_deadline_reader_stops_trickling_headers(self):
        class Trickle(io.BytesIO):
            def readinto(self, buffer):
                time.sleep(0.01)
                return super().readinto(memoryview(buffer)[:1])

        class Socket:
            def __init__(self):
                self.raw = Trickle(b"HTTP/1.1 200 OK\r\nContent-Length: 15\r\n\r\n{\"version\":\"x\"}")
            def makefile(self, *args, **kwargs):
                return self.raw
            def settimeout(self, timeout):
                pass

        started = time.monotonic()
        sock = llm._DeadlineSocket(Socket(), started + 0.035)
        response = llm.http.client.HTTPResponse(sock)
        with self.assertRaises(TimeoutError):
            response.begin()
        response.close()
        self.assertLess(time.monotonic() - started, 0.3)

    def test_blocked_header_open_returns_at_deadline_and_closes_late_response(self):
        release = threading.Event()
        closed = threading.Event()
        response = Mock()
        response.close.side_effect = closed.set
        def post(*args, **kwargs):
            release.wait(2)
            return response
        with patch.object(llm.requests, "post", side_effect=post):
            try:
                started = time.monotonic()
                with self.assertRaises(llm.StreamInterrupted):
                    llm._open_stream("unused", started + 0.035, threading.Event())
                self.assertLess(time.monotonic() - started, 0.3)
            finally:
                release.set()
            self.assertTrue(closed.wait(2))

    def test_blocked_body_is_interrupted_at_deadline(self):
        shutdown = threading.Event()
        class Socket:
            def shutdown(self, how):
                shutdown.set()
        sock = Socket()
        response = Mock(status_code=200)
        response.headers = {}
        response.raw._fp.fp.raw._sock = sock
        def read(*args, **kwargs):
            if not shutdown.wait(2):
                raise AssertionError("socket was not interrupted")
            raise OSError("interrupted")
        response.raw.read1.side_effect = read
        brain = llm.Brain(provider="openai")
        brain.openai_url = "http://localhost:1234/v1"
        with patch.object(llm.socket, "socket", Socket), \
             patch.object(llm, "_STREAM_TIMEOUT", 0.035), \
             patch.object(llm.requests, "post", return_value=response):
            started = time.monotonic()
            with self.assertRaises(llm.StreamInterrupted):
                list(brain.stream_text("hello", threading.Event()))
            self.assertLess(time.monotonic() - started, 0.3)
        response.close.assert_called_once()
        self.assertEqual(brain.history, [])

    def test_stream_total_bytes_and_output_are_bounded(self):
        brain = llm.Brain(provider="openai")
        brain.openai_url = "http://localhost:1234/v1"
        response = Mock(status_code=200, raw=None)
        response.headers = {}
        response.iter_content.return_value = iter([b": ignored\n"] * 30 + [b"data: [DONE]\n"])
        with patch.object(llm, "_STREAM_MAX_BYTES", 100, create=True), \
             patch.object(llm.requests, "post", return_value=response):
            with self.assertRaises(llm.StreamInterrupted):
                list(brain.stream_text("hello", threading.Event()))
        response.close.assert_called_once()
        self.assertEqual(brain.history, [])

    def test_stream_output_cap_before_yield(self):
        brain = llm.Brain(provider="openai")
        brain.openai_url = "http://localhost:1234/v1"
        response = Mock(status_code=200, raw=None)
        response.headers = {}
        response.iter_content.return_value = iter([b'data: {"choices":[{"delta":{"content":"long answer"}}]}\n',
                                                  b'data: [DONE]\n'])
        with patch.object(llm, "_STREAM_MAX_CHARS", 4, create=True), \
             patch.object(llm.requests, "post", return_value=response):
            with self.assertRaises(llm.StreamInterrupted):
                next(brain.stream_text("hello", threading.Event()))
        response.close.assert_called_once()
        self.assertEqual(brain.history, [])

    def test_stream_deadline_checked_during_trickle(self):
        brain = llm.Brain(provider="openai")
        brain.openai_url = "http://localhost:1234/v1"
        response = Mock(status_code=200, raw=None)
        response.headers = {}
        def chunks():
            for _ in range(20):
                time.sleep(0.01)
                yield b": heartbeat\n"
            yield b"data: [DONE]\n"
        response.iter_content.return_value = chunks()
        with patch.object(llm, "_STREAM_TIMEOUT", 0.03, create=True), \
             patch.object(llm.requests, "post", return_value=response):
            with self.assertRaises(llm.StreamInterrupted):
                list(brain.stream_text("hello", threading.Event()))
        response.close.assert_called_once()
