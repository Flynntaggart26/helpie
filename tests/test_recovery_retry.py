from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "core"))
import audit
import server


class RecoveryRetryTests(unittest.TestCase):
    def test_recovery_retry(self):
        self.assertEqual([server.retry_delay(i) for i in range(7)], [.5, 1, 2, 4, 8, 8, 8])

    def test_retry_bounds(self):
        self.assertEqual(server.retry_delay(-1), .5)
        self.assertEqual(server.retry_delay(10**100), 8)

    def test_session_metadata_does_not_expose_token(self):
        handler = server.Handler.__new__(server.Handler)
        handler.app = SimpleNamespace(api_token="synthetic-private-token", session_id="public-session")
        handler.path = "/api/health"
        handler._trusted_local_request = Mock(return_value=True)
        handler._json = Mock()
        handler.do_GET()
        health = handler._json.call_args.args[0]
        self.assertEqual(health["session_id"], "public-session")
        self.assertNotIn(handler.app.api_token, str(health))
        handler._send = Mock()
        handler._static("/")
        html = handler._send.call_args.args[1].decode("utf-8")
        self.assertIn('content="public-session"', html)
        self.assertIn('content="500,1000,2000,4000,8000"', html)
        self.assertIn(handler.app.api_token, html)

    def test_audit_omits_synthetic_secret(self):
        with tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parent) as directory:
            path = Path(directory) / "audit.jsonl"
            secret = "synthetic-secret-7cf6a1"
            with patch.object(audit, "LOG_FILE", path):
                audit.log("Connection restored", detail=secret, source="settings")
                self.assertEqual(len(audit.tail()), 1)
            self.assertNotIn(secret, path.read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
