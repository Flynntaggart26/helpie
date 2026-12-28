from __future__ import annotations

import importlib.util
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "core"))

import config
from build_exe import assert_porcupine_data


def load_module(name: str, filename: str):
    spec = importlib.util.spec_from_file_location(name, ROOT / "core" / filename)
    module = importlib.util.module_from_spec(spec)
    with patch.dict(sys.modules, {name: module}):
        spec.loader.exec_module(module)
    return module


class PackagedPathTests(unittest.TestCase):
    def test_porcupine_assets_are_required(self):
        with tempfile.TemporaryDirectory() as temp:
            bundle = Path(temp)
            with self.assertRaises(RuntimeError):
                assert_porcupine_data(bundle)
            root = bundle / "_internal" / "pvporcupine"
            for name in ("lib/common/porcupine_params.pv",
                         "resources/keyword_files/windows/jarvis_windows.ppn",
                         "resources/keyword_files/windows/computer_windows.ppn"):
                path = root / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(b"fixture")
            assert_porcupine_data(bundle)

    def test_assets_use_bundle_root_when_module_location_differs(self):
        with tempfile.TemporaryDirectory() as temp, patch.object(config, "APP_DIR", Path(temp)):
            plugins = load_module("test_packaged_plugins", "plugins.py")
            updater = load_module("test_packaged_updater", "updater.py")
            self.assertEqual(plugins.PLUGINS_DIR, Path(temp) / "plugins")
            self.assertEqual(plugins.SCHEMA_PATH, Path(temp) / "core" / "plugin_schema.json")
            self.assertEqual(updater.VERSION_FILE, Path(temp) / "VERSION")


if __name__ == "__main__":
    unittest.main()
