from __future__ import annotations

import json
import sys
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "core"))
import config
import history


def temporary_project_dir():
    return tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parent)


class RecoveryAtomicTests(unittest.TestCase):
    def test_atomic_json(self):
        with temporary_project_dir() as directory:
            path = Path(directory) / "sample.json"
            config.atomic_json(path, {"v": 2})
            self.assertEqual(json.loads(path.read_text(encoding="utf-8")), {"v": 2})

    def test_disk_full_preserves_settings_and_history(self):
        with temporary_project_dir() as directory:
            root = Path(directory)
            settings, chats = root / "settings.json", root / "history.json"
            settings.write_bytes(b'{"v":1}')
            chats.write_bytes(b'[]')
            with patch.object(config, "DATA_DIR", root), patch.object(config, "SETTINGS_PATH", settings), \
                 patch.object(history, "PATH", chats):
                store = history.History()
                with patch.object(config.os, "fsync", side_effect=OSError("disk full")):
                    with self.assertRaises(OSError):
                        config.save({"user_name": "test"})
                    store.append("user", "test")
                self.assertEqual(settings.read_bytes(), b'{"v":1}')
                self.assertEqual(chats.read_bytes(), b'[]')
                self.assertEqual(set(root.iterdir()), {settings, chats})

    def test_concurrent_writes_are_complete(self):
        with temporary_project_dir() as directory:
            path = Path(directory) / "sample.json"
            with ThreadPoolExecutor(max_workers=8) as pool:
                list(pool.map(lambda n: config.atomic_json(path, {"v": n, "text": str(n) * 1000}), range(80)))
            value = json.loads(path.read_text(encoding="utf-8"))
            self.assertEqual(value["text"], str(value["v"]) * 1000)
            self.assertEqual(list(path.parent.iterdir()), [path])

    def test_malformed_settings_and_history_are_not_overwritten(self):
        with temporary_project_dir() as directory:
            root = Path(directory)
            settings, chats = root / "settings.json", root / "history.json"
            settings.write_bytes(b'{broken')
            chats.write_bytes(b'[broken')
            with patch.object(config, "DATA_DIR", root), patch.object(config, "SETTINGS_PATH", settings), \
                 patch.object(history, "PATH", chats):
                cfg = config.load()
                with self.assertRaises(OSError):
                    config.save(cfg)
                store = history.History()
                store.append("user", "test")
                self.assertEqual(settings.read_bytes(), b'{broken')
                self.assertEqual(chats.read_bytes(), b'[broken')

    def test_settings_encrypt_before_write(self):
        with temporary_project_dir() as directory:
            root = Path(directory)
            path = root / "settings.json"
            protector = Mock()
            protector.protect.return_value = "protected"
            with patch.object(config, "DATA_DIR", root), patch.object(config, "SETTINGS_PATH", path), \
                 patch.object(config, "dpapi", protector):
                config.save({"api_key": "synthetic"})
            saved = json.loads(path.read_text(encoding="utf-8"))
            self.assertEqual(saved["api_key_enc"], "protected")
            self.assertNotIn("api_key", saved)

    def test_unexpected_history_shape_is_preserved(self):
        with temporary_project_dir() as directory:
            path = Path(directory) / "history.json"
            for original in (b'{"chats":[]}', b'[{"messages":null}]', b'\xff',
                             b'[{}]', b'[{"messages":[{}]}]', b'[{"messages":[{"text":null}]}]'):
                with self.subTest(original=original):
                    path.write_bytes(original)
                    with patch.object(history, "PATH", path):
                        store = history.History()
                        store.append("user", "test")
                    self.assertEqual(path.read_bytes(), original)

    def test_legacy_history_with_missing_optional_metadata_still_loads(self):
        with temporary_project_dir() as directory:
            path = Path(directory) / "history.json"
            path.write_text('[{"messages":[{"text":"old message"}]}]', encoding="utf-8")
            with patch.object(history, "PATH", path):
                store = history.History()
                self.assertEqual(store.current_chat()["messages"][0]["text"], "old message")
                store.append("user", "new message")
            self.assertEqual(len(json.loads(path.read_text(encoding="utf-8"))[0]["messages"]), 2)

    def test_invalid_chat_metadata_preserved(self):
        with temporary_project_dir() as directory:
            path = Path(directory) / "history.json"
            for field, value in (("id", {}), ("title", 42), ("created", None), ("updated", [])):
                with self.subTest(field=field):
                    original = json.dumps([{field: value, "messages": [{"text": "old"}]}]).encode()
                    path.write_bytes(original)
                    with patch.object(history, "PATH", path):
                        store = history.History()
                        store.append("user", "new")
                    self.assertEqual(path.read_bytes(), original)

    def test_invalid_recall_link_is_still_removed(self):
        with temporary_project_dir() as directory:
            path = Path(directory) / "history.json"
            path.write_text('[{"id":"old","messages":[{"text":"old"}],"recall_note":42}]',
                            encoding="utf-8")
            with patch.object(history, "PATH", path):
                store = history.History(recall_enabled=False)
                self.assertEqual(store.current, "old")
            self.assertNotIn("recall_note", json.loads(path.read_text(encoding="utf-8"))[0])

    def test_failed_legacy_migration_removes_all_plaintext_fields(self):
        with temporary_project_dir() as directory:
            root = Path(directory)
            path = root / "settings.json"
            path.write_text(json.dumps({"api_key": "old", "api_key_enc": "token",
                                        "openai_key": "legacy"}), encoding="utf-8")
            protector = Mock()
            protector.unprotect.return_value = "decrypted"
            protector.protect.return_value = ""
            with patch.object(config, "DATA_DIR", root), patch.object(config, "SETTINGS_PATH", path), \
                 patch.object(config, "dpapi", protector):
                config.load()
            saved = json.loads(path.read_text(encoding="utf-8"))
            self.assertNotIn("api_key", saved)
            self.assertNotIn("openai_key", saved)
            self.assertEqual(saved["api_key_enc"], "token")

    def test_replace_and_encryption_failures_preserve_settings(self):
        with temporary_project_dir() as directory:
            root = Path(directory)
            path = root / "settings.json"
            path.write_bytes(b'{"v":1}')
            protector = Mock()
            protector.protect.return_value = ""
            with patch.object(config, "DATA_DIR", root), patch.object(config, "SETTINGS_PATH", path), \
                 patch.object(config, "dpapi", protector):
                with self.assertRaises(RuntimeError):
                    config.save({"api_key": "synthetic"})
                with patch.object(config.os, "replace", side_effect=OSError("failed")):
                    with self.assertRaises(OSError):
                        config.save({"user_name": "test"})
            self.assertEqual(path.read_bytes(), b'{"v":1}')
            self.assertEqual(list(root.iterdir()), [path])
