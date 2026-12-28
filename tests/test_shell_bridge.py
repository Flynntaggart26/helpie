from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


class ShellBridgeTests(unittest.TestCase):
    def test_primary_once_posts_once_and_rejects_failed_or_oversized_responses(self):
        sys.path.insert(0, str(ROOT / "core"))
        import shell

        seen = []
        payload = [b"\x89PNG\r\n\x1a\nfixture"]
        status = [200]

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                self.send_response(200)
                self.send_header("X-Helpie-Capture-Generation", "7")
                self.end_headers()

            def do_POST(self):
                seen.append((self.path, self.headers.get("X-Helpie-Control-Token"),
                             self.headers.get("X-Helpie-Capture-Generation")))
                self.send_response(status[0])
                self.send_header("Content-Type", "image/png")
                self.send_header("Content-Length", str(len(payload[0])))
                self.send_header("X-Helpie-Captured-At", "123")
                self.send_header("X-Helpie-Capture-Target", "Primary display")
                self.end_headers()
                self.wfile.write(payload[0])

            def log_message(self, *args):
                pass

        with HTTPServer(("127.0.0.1", 0), Handler) as server, patch.dict(
            os.environ, HELPIE_CONTROL_PORT=str(server.server_port), HELPIE_CONTROL_TOKEN="fixture-token"
        ):
            worker = threading.Thread(target=server.serve_forever, daemon=True)
            worker.start()
            try:
                result = shell.capture_primary_once()
                self.assertEqual(result, (payload[0], {"captured_at_ms": "123", "target": "Primary display"}))
                status[0] = 409
                self.assertIsNone(shell.capture_primary_once())
                status[0] = 200
                with patch.object(shell, "MAX_CAPTURE_BYTES", 8):
                    self.assertIsNone(shell.capture_primary_once())
                self.assertEqual(seen, [("/capture-primary-once", "fixture-token", "7")] * 3)
                self.assertIsNone(shell.capture_latest_frame(buffered=True))
                self.assertEqual(len(seen), 3)
            finally:
                server.shutdown()
                worker.join(2)

    def test_consent_cancel_during_generation_lookup_prevents_post(self):
        sys.path.insert(0, str(ROOT / "core"))
        import shell

        entered, release = threading.Event(), threading.Event()
        generations = []
        def generation(*args):
            generations.append("7")
            if len(generations) == 1:
                entered.set()
                release.wait(2)
            return "7"

        response = unittest.mock.MagicMock()
        response.__enter__.return_value.status = 200
        results = []
        with patch.dict(os.environ, HELPIE_CONTROL_PORT="1234", HELPIE_CONTROL_TOKEN="fixture-token"), \
             patch.object(shell, "_native_capture_generation", side_effect=generation, create=True), \
             patch.object(shell, "_local_http", return_value=response) as http:
            worker = threading.Thread(target=lambda: results.append(shell.capture_primary_once()))
            worker.start()
            self.assertTrue(entered.wait(2))
            self.assertTrue(shell.stop_live_capture())
            release.set()
            worker.join(2)
            self.assertFalse(worker.is_alive())
            self.assertEqual(results, [None])
            self.assertEqual(http.call_count, 1)
            self.assertEqual(http.call_args.args[1], "capture-stop")
            self.assertEqual(http.call_args.kwargs["generation"], "7")

    def test_failed_consent_cancel_blocks_capture_until_reconciled(self):
        sys.path.insert(0, str(ROOT / "core"))
        import shell

        response = unittest.mock.MagicMock()
        response.__enter__.return_value.status = 200
        with patch.dict(os.environ, HELPIE_CONTROL_PORT="1234", HELPIE_CONTROL_TOKEN="fixture-token"), \
             patch.object(shell, "_capture_blocked", False), \
             patch.object(shell, "_native_capture_generation", return_value="7"), \
             patch.object(shell, "_local_http", side_effect=OSError("offline")) as http:
            self.assertFalse(shell.stop_live_capture())
            self.assertIsNone(shell.capture_primary_once())
            self.assertEqual(http.call_count, 1)
            http.side_effect = None
            http.return_value = response
            self.assertTrue(shell.stop_live_capture())
            self.assertFalse(shell._capture_blocked)

    def test_real_environment_and_local_control_request(self):
        seen = []

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                seen.append((self.path, self.headers.get("X-Helpie-Control-Token")))
                self.send_response(200)
                self.end_headers()

            def log_message(self, *args):
                pass

        with tempfile.TemporaryDirectory() as data, HTTPServer(("127.0.0.1", 0), Handler) as server:
            worker = threading.Thread(target=server.handle_request, daemon=True)
            worker.start()
            env = os.environ.copy()
            env.update(HELPIE_CONTROL_PORT=str(server.server_port), HELPIE_CONTROL_TOKEN="fixture-token",
                       HELPIE_DATA_DIR=data, HELPIE_NO_BROWSER="", PYTHONPATH=str(ROOT / "core"))
            result = subprocess.run([sys.executable, "-c", "import shell; "
                                     "assert shell.control_port() is not None; "
                                     "assert shell.available(); assert shell.request('companion')"],
                                    env=env, capture_output=True, text=True, timeout=10)
            worker.join(timeout=2)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(seen, [("/companion", "fixture-token")])

    def test_no_shell_and_browser_disabled(self):
        with tempfile.TemporaryDirectory() as data:
            env = os.environ.copy()
            env.pop("HELPIE_CONTROL_PORT", None)
            env.pop("HELPIE_CONTROL_TOKEN", None)
            env.update(HELPIE_DATA_DIR=data, HELPIE_NO_BROWSER="1", PYTHONPATH=str(ROOT / "core"))
            result = subprocess.run([sys.executable, "-c", "import shell; "
                                     "assert shell.control_port() is None; "
                                     "assert shell.available(); assert not shell.request('full')"],
                                    env=env, capture_output=True, text=True, timeout=10)
            self.assertEqual(result.returncode, 0, result.stderr)



class FrozenHttpTests(unittest.TestCase):
    def test_local_bridge_does_not_initialize_default_https_or_follow_redirects(self):
        sys.path.insert(0, str(ROOT / "core"))
        import shell
        seen = []
        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                seen.append((self.path, self.headers.get("X-Helpie-Control-Token")))
                self.send_response(302 if self.path == "/redirect" else 200)
                if self.path == "/redirect":
                    self.send_header("Location", "/unexpected")
                self.send_header("X-Helpie-Companion-Active", "yes")
                self.send_header("X-Helpie-Capture-Generation", "7")
                self.end_headers()
            def log_message(self, *args):
                pass
        with HTTPServer(("127.0.0.1", 0), Handler) as server, patch.dict(
            os.environ, HELPIE_CONTROL_PORT=str(server.server_port), HELPIE_CONTROL_TOKEN="fixture"
        ), patch("urllib.request.build_opener", side_effect=FileNotFoundError("frozen SSL")):
            worker = threading.Thread(target=server.serve_forever, daemon=True)
            worker.start()
            try:
                self.assertTrue(shell.request("companion"))
                self.assertTrue(shell.live_capture_status()["companion_active"])
                self.assertEqual(shell._native_capture_generation(server.server_port, "fixture", 2), "7")
                self.assertFalse(shell.request("redirect"))
                self.assertEqual([p for p, _ in seen], ["/companion", "/capture-status", "/capture-status", "/redirect"])
                self.assertTrue(all(t == "fixture" for _, t in seen))
            finally:
                server.shutdown()
                worker.join(2)


if __name__ == "__main__":
    unittest.main()
