from __future__ import annotations

import hashlib
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "core"))
import updater


class ReleaseUpdateTests(unittest.TestCase):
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
