from __future__ import annotations

import sys
import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "core"))
import llm


class OllamaStartupTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parent)
        self.addCleanup(self.temp.cleanup)
        llm._ollama_process = None
        self.addCleanup(setattr, llm, "_ollama_process", None)

    def test_disabled_never_probes_or_starts(self):
        with patch.object(llm, "_ollama_ready") as probe, patch.object(llm.subprocess, "Popen") as start:
            self.assertEqual(llm.ensure_local("http://127.0.0.1:11434", False), "disabled")
            probe.assert_not_called()
            start.assert_not_called()

    def test_remote_and_malformed_never_start(self):
        with patch.object(llm, "_ollama_ready") as probe, patch.object(llm.subprocess, "Popen") as start:
            for url in ("http://example.com:11434", "http://localhost:11435", "http://localhost.evil:11434",
                        "http://localhost:11434@evil", "https://localhost:11434", "http://127.0.0.1:11434/path"):
                with self.subTest(url=url):
                    self.assertEqual(llm.ensure_local(url, True), "remote")
            probe.assert_not_called()
            start.assert_not_called()

    def test_parallel_start_launches_once(self):
        proc = Mock()
        proc.poll.return_value = None
        started = threading.Event()
        def start(*args, **kwargs):
            started.set()
            return proc
        with patch.object(llm, "_ollama_ready", side_effect=lambda deadline: started.is_set()), \
             patch.object(llm, "_ollama_executable", return_value=Path(self.temp.name) / "ollama.exe"), \
             patch.object(llm.subprocess, "Popen", side_effect=start) as launch:
            with ThreadPoolExecutor(max_workers=2) as pool:
                results = list(pool.map(lambda _: llm.ensure_local("http://localhost:11434", True), range(2)))
            self.assertEqual(results, ["ready", "ready"])
            self.assertEqual(launch.call_count, 1)
            self.assertEqual(launch.call_args.args[0], [str(Path(self.temp.name) / "ollama.exe"), "serve"])
            self.assertFalse(launch.call_args.kwargs.get("shell", False))

    def test_timeout_can_retry_without_duplicate_live_process(self):
        proc = Mock()
        proc.poll.return_value = None
        with patch.object(llm, "_ollama_ready", return_value=False), \
             patch.object(llm, "_ollama_executable", return_value=Path(self.temp.name) / "ollama.exe"), \
             patch.object(llm, "_OLLAMA_START_TIMEOUT", 0), \
             patch.object(llm.subprocess, "Popen", return_value=proc) as launch:
            self.assertEqual(llm.ensure_local("http://localhost:11434", True), "retry")
            self.assertEqual(llm.ensure_local("http://localhost:11434", True), "retry")
            self.assertEqual(launch.call_count, 1)

    def test_missing_install_is_retryable(self):
        with patch.object(llm, "_ollama_ready", return_value=False), \
             patch.object(llm, "_ollama_executable", return_value=None), \
             patch.object(llm.subprocess, "Popen") as launch:
            self.assertEqual(llm.ensure_local("http://localhost:11434", True), "not_installed")
            launch.assert_not_called()

    def test_existing_service_does_not_launch(self):
        with patch.object(llm, "_ollama_ready", return_value=True), \
             patch.object(llm, "_ollama_executable") as locate, \
             patch.object(llm.subprocess, "Popen") as launch:
            self.assertEqual(llm.ensure_local("http://127.0.0.1:11434/", True), "ready")
            locate.assert_not_called()
            launch.assert_not_called()

    def test_launch_failure_is_retryable(self):
        with patch.object(llm, "_ollama_ready", return_value=False), \
             patch.object(llm, "_ollama_executable", return_value=Path(self.temp.name) / "ollama.exe"), \
             patch.object(llm.subprocess, "Popen", side_effect=OSError):
            self.assertEqual(llm.ensure_local("http://localhost:11434", True), "retry")

    def test_revocation_while_waiting_for_launch_lock_prevents_start(self):
        allowed = True
        entered = threading.Event()

        def attempt():
            entered.set()
            return llm.ensure_local("http://localhost:11434", True, authorized=lambda: allowed)

        with patch.object(llm, "_ollama_ready", return_value=False), \
             patch.object(llm, "_ollama_executable", return_value=Path(self.temp.name) / "ollama.exe"), \
             patch.object(llm.subprocess, "Popen") as launch, ThreadPoolExecutor(max_workers=1) as pool:
            with llm._ollama_lock:
                future = pool.submit(attempt)
                self.assertTrue(entered.wait(2))
                allowed = False
            self.assertEqual(future.result(timeout=2), "disabled")
            launch.assert_not_called()

    def test_revocation_during_executable_lookup_prevents_start(self):
        allowed = True

        def locate():
            nonlocal allowed
            with llm.ollama_authority_lock:
                allowed = False
            return Path(self.temp.name) / "ollama.exe"

        with patch.object(llm, "_ollama_ready", return_value=False), \
             patch.object(llm, "_ollama_executable", side_effect=locate), \
             patch.object(llm.subprocess, "Popen") as launch:
            self.assertEqual(llm.ensure_local("http://localhost:11434", True,
                                             authorized=lambda: allowed), "disabled")
            launch.assert_not_called()
