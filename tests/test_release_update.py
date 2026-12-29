from __future__ import annotations

import hashlib
import io
import json
import os
import sys
import tempfile
import unittest
import zipfile
from contextlib import ExitStack
from pathlib import Path
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "core"))
import updater
import config
import audit


class ReleaseUpdateTests(unittest.TestCase):
    def isolated_profile(self, stack, profile):
        for name, value in {"DATA_DIR": profile, "SETTINGS_PATH": profile / "settings.json",
                            "NOTES_PATH": profile / "notes.md", "PORT_PATH": profile / "port.txt"}.items():
            stack.enter_context(patch.object(config, name, value))
        stack.enter_context(patch.object(audit, "LOG_FILE", profile / "audit.jsonl"))
        stack.enter_context(patch.dict(os.environ, {"GEMINI_API_KEY": "", "HELPIE_API_KEY": ""}))

    def test_clean_profile_round_trip(self):
        with tempfile.TemporaryDirectory() as root, ExitStack() as stack:
            profile = Path(root) / "clean profile with spaces"
            self.isolated_profile(stack, profile)
            settings = config.load()
            self.assertFalse((profile / "settings.json").exists())
            settings.update(provider="ollama", voice="tr-TR-EmelNeural", language="tr-TR", rate="+10%")
            config.save(settings)
            loaded = config.load()
            for key in ("provider", "voice", "language", "rate"):
                self.assertEqual(loaded[key], settings[key])

    def test_legacy_profile_migration_and_source_upgrade(self):
        with tempfile.TemporaryDirectory() as root, ExitStack() as stack:
            app = Path(root) / "Helpie app with spaces"
            profile = app / "data"
            profile.mkdir(parents=True)
            self.isolated_profile(stack, profile)
            # A deterministic test protector exercises migration without using a real credential.
            protector = Mock()
            protector.protect.side_effect = lambda value: "test-protected:" + value[::-1]
            protector.unprotect.side_effect = lambda token: token.removeprefix("test-protected:")[::-1]
            stack.enter_context(patch.object(config, "dpapi", protector))
            legacy = {"provider": "openai", "voice": "tr-TR-AhmetNeural", "language": "tr-TR",
                      "openai_key": "synthetic-test-key", "theme": "light"}
            (profile / "settings.json").write_text(json.dumps(legacy), encoding="utf-8")
            (app / "VERSION").write_text("1.16.23", encoding="utf-8")
            migrated = config.load()
            config.save(migrated)
            saved = json.loads((profile / "settings.json").read_text(encoding="utf-8"))
            self.assertNotIn("openai_key", saved)
            self.assertIn("openai_key_enc", saved)
            self.assertEqual(config.load()["openai_key"], legacy["openai_key"])

            archive = io.BytesIO()
            with zipfile.ZipFile(archive, "w") as bundle:
                bundle.writestr("release/helpie.py", "# synthetic entry point")
                bundle.writestr("release/VERSION", "1.16.24")
                bundle.writestr("release/data/settings.json", '{"theme":"overwritten"}')
            payload = archive.getvalue()
            response = Mock(content=payload)
            url = f"https://github.com/{updater.REPO}/releases/download/v1.16.24/helpie.zip"
            release = {"available": True, "url": url, "url_sha256": hashlib.sha256(payload).hexdigest()}
            stack.enter_context(patch.object(updater, "APP_DIR", app))
            stack.enter_context(patch.object(updater, "packaged", return_value=False))
            stack.enter_context(patch.object(updater.requests, "get", return_value=response))
            restart = stack.enter_context(patch.object(updater, "_restart"))
            self.assertTrue(updater.apply(url, release)["ok"])
            restart.assert_called_once_with()
            self.assertEqual((app / "VERSION").read_text(encoding="utf-8"), "1.16.24")
            loaded = config.load()
            for key in ("provider", "voice", "language", "theme", "openai_key"):
                self.assertEqual(loaded[key], legacy[key])
            self.assertEqual(json.loads((profile / "settings.json").read_text(encoding="utf-8")), saved)

    def test_release_record_supplies_exact_asset_digest(self):
        digest = "A" * 64
        name = "Helpie_1.16.24_x64-setup.exe"
        url = f"https://github.com/{updater.REPO}/releases/download/v1.16.24/{name}"
        response = Mock(status_code=200)
        response.json.return_value = {
            "tag_name": "v1.16.24",
            "body": f"| `{name}` | 123 B | {digest} |",
            "assets": [{"name": name, "browser_download_url": url}],
        }
        with patch.object(updater, "current_version", return_value="1.16.23"), \
             patch.object(updater.requests, "get", return_value=response):
            release = updater.check()
        self.assertTrue(release["available"])
        self.assertEqual(release["installer_sha256"], digest.lower())
        self.assertEqual(updater._asset_digest({"name": "other.exe"}, response.json.return_value["body"]), "")
        self.assertEqual(updater._asset_digest({"digest": "sha256:" + digest}, ""), digest.lower())

    def test_missing_digest_refuses_download(self):
        url = f"https://github.com/{updater.REPO}/releases/download/v1.16.24/Helpie-setup.exe"
        with patch.object(updater.requests, "get") as download:
            self.assertFalse(updater._apply_installer(url, "")["ok"])
            download.assert_not_called()

    def test_release_update(self):
        with tempfile.TemporaryDirectory() as root:
            profile = Path(root) / "profile with spaces"
            profile.mkdir()
            candidate = profile / "candidate.exe"
            candidate.write_bytes(b"MZ synthetic installer")
            digest = hashlib.sha256(candidate.read_bytes()).hexdigest()
            self.assertFalse(updater.verify_candidate(candidate, "0" * 64))
            self.assertTrue(updater.verify_candidate(candidate, digest))
            self.assertFalse(updater.verify_candidate(candidate, "invalid"))
            self.assertFalse(updater.verify_candidate(profile / "missing", digest))

    def test_installer_handoff_once_and_preferences_preserved(self):
        with tempfile.TemporaryDirectory() as root:
            profile = Path(root) / "profile with spaces"
            profile.mkdir()
            settings = profile / "settings.json"
            settings.write_text('{"theme":"dark"}', encoding="utf-8")
            payload = b"MZ synthetic installer"
            digest = hashlib.sha256(payload).hexdigest()
            response = Mock()
            response.iter_content.return_value = [payload]
            url = f"https://github.com/{updater.REPO}/releases/download/v1.16.24/Helpie-setup.exe"
            release = {"available": True, "installer": url, "installer_sha256": digest}
            with patch.object(updater, "packaged", return_value=True), \
                 patch.object(updater.tempfile, "gettempdir", return_value=str(profile)), \
                 patch.object(updater.requests, "get", return_value=response), \
                 patch.object(updater.subprocess, "Popen") as launch:
                result = updater._apply("", release)
                self.assertTrue(result["ok"])
                launch.assert_called_once()
                args, kwargs = launch.call_args
                self.assertEqual(kwargs["cwd"], str(profile))
                self.assertTrue(args[0][-1].endswith(".cmd"))
                self.assertNotIn(os.sep, args[0][-1])
                self.assertEqual(settings.read_text(encoding="utf-8"), '{"theme":"dark"}')

    def test_corrupt_download_never_launches_or_changes_profile(self):
        with tempfile.TemporaryDirectory() as root:
            profile = Path(root)
            settings = profile / "settings.json"
            settings.write_text("unchanged", encoding="utf-8")
            response = Mock()
            response.iter_content.return_value = [b"MZ corrupt"]
            url = f"https://github.com/{updater.REPO}/releases/download/v1.16.24/Helpie-setup.exe"
            release = {"available": True, "installer": url, "installer_sha256": "0" * 64}
            with patch.object(updater, "packaged", return_value=True), \
                 patch.object(updater.tempfile, "gettempdir", return_value=str(profile)), \
                 patch.object(updater.requests, "get", return_value=response), \
                 patch.object(updater.subprocess, "Popen") as launch:
                self.assertFalse(updater._apply("", release)["ok"])
                launch.assert_not_called()
                self.assertEqual(list(profile.iterdir()), [settings])
                self.assertEqual(settings.read_text(encoding="utf-8"), "unchanged")
