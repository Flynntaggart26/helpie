from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "core"))
import audit
import server


class RecoveryRetryTests(unittest.TestCase):
    def test_recovery_retry(self):
        self.assertEqual([server.retry_delay(i) for i in range(7)], [.5, 1, 2, 4, 8, 8, 8])

    def test_retry_bounds(self):
        self.assertEqual(server.retry_delay(-1), .5)
        self.assertEqual(server.retry_delay(10**100), 8)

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
