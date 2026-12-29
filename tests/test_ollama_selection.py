from __future__ import annotations

import sys
import tempfile
import unittest
import io
from pathlib import Path
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "core"))
import llm


class OllamaSelectionTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parent)
        self.addCleanup(self.temp.cleanup)

    def test_ollama_selection(self):
        models = [{"name": "qwen3-vl:8b", "capabilities": ["vision"]}]
        self.assertEqual(llm.select_model("qwen3-vl:8b", models, True), "qwen3-vl:8b")
        self.assertIsNone(llm.select_model("qwen3-vl:8b", [], True))

    def test_selection_requires_verified_vision_and_only_suggests_unambiguous_model(self):
        models = [{"name": "text", "capabilities": ["completion"]},
                  {"name": "vision", "capabilities": ["vision"]}]
        self.assertEqual(llm.select_model("text", models, True), "vision")
        self.assertEqual(llm.select_model("text", models, False), "text")
        models.append({"name": "other", "capabilities": ["vision"]})
        self.assertIsNone(llm.select_model("missing", models, True))
        self.assertIsNone(llm.select_model("unknown", [{"name": "unknown"}], True))

    def test_timeout_does_not_change_saved_address(self):
        settings = {"ollama_url": "http://localhost:11434", "ollama_model": "saved"}
        with patch.object(llm.http.client, "HTTPConnection", side_effect=TimeoutError):
            self.assertIsNone(llm.list_ollama_models(settings["ollama_url"]))
        self.assertEqual(settings, {"ollama_url": "http://localhost:11434", "ollama_model": "saved"})

    def test_remote_addresses_never_connect(self):
        with patch.object(llm.http.client, "HTTPConnection") as connect:
            for url in ("http://example.com:11434", "http://localhost.evil:11434",
                        "http://localhost:11434@evil", "http://127.0.0.1:11434/path"):
                self.assertIsNone(llm.list_ollama_models(url))
            connect.assert_not_called()

    def test_redirect_is_not_followed(self):
        with patch.object(llm.http.client, "HTTPConnection") as connect:
            connect.return_value.getresponse.return_value.status = 302
            self.assertIsNone(llm.list_ollama_models("http://localhost:11434"))
            self.assertEqual(connect.call_count, 1)

    def test_slow_drip_headers_and_body_obey_total_deadline(self):
        for response in (
            b"HTTP/1.1 200 OK\r\nX-Slow: " + b"x" * 100 + b"\r\nContent-Length: 13\r\n\r\n{\"models\":[]}",
            b"HTTP/1.1 200 OK\r\nContent-Length: 113\r\n\r\n" + b" " * 100 + b'{"models":[]}',
        ):
            with self.subTest(response=response[:25]):
                clock = [0.0]

                class SlowReader(io.RawIOBase):
                    def __init__(self, sock):
                        self.sock = sock
                        self.position = 0

                    def readable(self):
                        return True

                    def readinto(self, target):
                        if self.position == len(response):
                            return 0
                        if self.sock.timeout < 0.2:
                            clock[0] += self.sock.timeout
                            raise TimeoutError
                        clock[0] += 0.2
                        target[0] = response[self.position]
                        self.position += 1
                        return 1

                class SlowSocket:
                    timeout = 2

                    def settimeout(self, timeout):
                        self.timeout = timeout

                    def setsockopt(self, *args):
                        pass

                    def sendall(self, data):
                        pass

                    def makefile(self, mode, buffering=None):
                        raw = SlowReader(self)
                        return raw if buffering == 0 else io.BufferedReader(raw)

                    def close(self):
                        pass

                with patch.object(llm.time, "monotonic", side_effect=lambda: clock[0]), \
                     patch.object(llm.http.client.socket, "create_connection", return_value=SlowSocket()):
                    self.assertIsNone(llm.list_ollama_models("http://localhost:11434"))
                self.assertLessEqual(clock[0], 8.01)

    def test_local_tags_and_show_are_used_for_capabilities(self):
        import json
        responses = []
        for data in ({"models": [{"name": "text"}, {"name": "qwen3-vl:8b"}]},
                     {"capabilities": ["completion"]}, {"capabilities": ["vision", "completion"]}):
            response = Mock(status=200)
            response.read.return_value = json.dumps(data).encode()
            responses.append(response)
        connections = [Mock() for _ in responses]
        for connection, response in zip(connections, responses):
            connection.getresponse.return_value = response
        with patch.object(llm.http.client, "HTTPConnection", side_effect=connections) as connect:
            models = llm.list_ollama_models("http://localhost:11434")
        self.assertEqual(llm.select_model("text", models, True), "qwen3-vl:8b")
        self.assertEqual([c.args for c in connect.call_args_list], [("127.0.0.1", 11434)] * 3)
        self.assertEqual([c.request.call_args.args[:2] for c in connections],
                         [("GET", "/api/tags"), ("POST", "/api/show"), ("POST", "/api/show")])
        for connection in connections:
            connection.close.assert_called_once()

    def test_settings_route_only_suggests_and_explicit_save_persists(self):
        import json
        import config
        import server

        app = server.App.__new__(server.App)
        app.cfg = dict(config.DEFAULTS, provider="ollama", ollama_url="http://localhost:11434",
                       ollama_model="text", ollama_auto_start=False)
        app._live_capture_status = {"active": False}
        app.brain, app.speaker, app.bus = Mock(), Mock(), Mock()
        handler = server.Handler.__new__(server.Handler)
        handler.app, handler.path = app, "/api/ollama/models"
        handler._trusted_local_request = Mock(return_value=True)
        handler._authorized_api = Mock(return_value=True)
        handler._body = Mock(return_value={"vision": True, "url": "http://example.com"})
        handler._json = Mock()
        models = [{"name": "qwen3-vl:8b", "capabilities": ["vision"]}]
        with patch.object(llm, "list_ollama_models", return_value=models) as lookup, \
             patch.object(server.audit, "log"):
            handler.do_POST()
        lookup.assert_called_once_with("http://localhost:11434")
        self.assertEqual(handler._json.call_args.args[0]["suggested"], "qwen3-vl:8b")
        self.assertEqual(app.cfg["ollama_model"], "text")
        path = Path(self.temp.name) / "settings.json"
        with patch.object(config, "DATA_DIR", Path(self.temp.name)), \
             patch.object(config, "SETTINGS_PATH", path), \
             patch.object(server.actions, "set_background_mode"), \
             patch.object(server.actions, "set_screen_context_consent"), \
             patch.object(server.actions, "set_screen_capture_target"), \
             patch.object(server.actions, "weather", return_value=""), \
             patch.object(server.autostart, "enabled", return_value=False), \
             patch.object(server.audit, "log"):
            app.update_settings({"ollama_model": "qwen3-vl:8b"}, broadcast=False)
            saved = json.loads(path.read_text(encoding="utf-8"))
        self.assertEqual(saved["ollama_model"], "qwen3-vl:8b")
        self.assertEqual(saved["ollama_url"], "http://localhost:11434")
