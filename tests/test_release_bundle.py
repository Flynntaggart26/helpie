from __future__ import annotations

import json
import re
import tempfile
import unittest
import zipfile
from pathlib import Path

from build_exe import CORE_RUNTIME_FILES, UI_RUNTIME_FILES, verify_bundle
from core.plugin_policy import PLUGIN_RUNTIME_FILES, REVIEWED_BUNDLED_PLUGINS


class ReleaseBundleTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.version = "1.16.24"

    def make_bundle(self, *, omit=None, private=False, config_version=None,
                    stale=False, unsafe=False):
        version = self.version
        files = {
            "VERSION": version,
            "helpie.py": "source",
            "build_exe.py": "source",
            "build_sidecar.py": "source",
            "requirements.txt": "dependencies",
            "requirements-build.txt": "dependencies",
            "src-tauri/tauri.conf.json": json.dumps({"version": config_version or version}),
            "src-tauri/Cargo.toml": f'[package]\nname = "helpie"\nversion = "{version}"\n',
            "src-tauri/Cargo.lock": f'[[package]]\nname = "helpie"\nversion = "{version}"\n',
        }
        files.update({f"ui/{name}": "asset" for name in UI_RUNTIME_FILES})
        files.update({f"core/{name}": "asset" for name in CORE_RUNTIME_FILES})
        files.update({f"plugins/{plugin}/{name}": "asset"
                      for plugin in REVIEWED_BUNDLED_PLUGINS for name in PLUGIN_RUNTIME_FILES})
        with zipfile.ZipFile(self.root / f"helpie-v{version}.zip", "w") as archive:
            for name, content in files.items():
                if name != omit:
                    archive.writestr(name, content)
            if private:
                archive.writestr("data/settings.json", "{}")
            if unsafe:
                archive.writestr("../escape", "unsafe")
        with zipfile.ZipFile(self.root / f"Helpie_{version}_x64-portable.zip", "w") as archive:
            archive.writestr("helpie.exe", "exe")
            archive.writestr("basla.bat", "bat")
            archive.writestr("README-PORTABLE.txt", version)
            archive.writestr("helpie-core/helpie-core.exe", "exe")
            archive.writestr("helpie-core/_internal/VERSION", version)
            for name in UI_RUNTIME_FILES:
                if name != omit:
                    archive.writestr(f"helpie-core/_internal/ui/{name}",
                                     "stale" if stale and name == "note-3d.js" else "asset")
            for name in CORE_RUNTIME_FILES:
                archive.writestr(f"helpie-core/_internal/core/{name}", "asset")
            for plugin in REVIEWED_BUNDLED_PLUGINS:
                for name in PLUGIN_RUNTIME_FILES:
                    archive.writestr(f"helpie-core/_internal/plugins/{plugin}/{name}", "asset")
            for name in ("lib/common/porcupine_params.pv",
                         "resources/keyword_files/windows/jarvis_windows.ppn",
                         "resources/keyword_files/windows/computer_windows.ppn"):
                archive.writestr(f"helpie-core/_internal/pvporcupine/{name}", "asset")
        setup = self.root / "src-tauri/target/release/bundle/nsis/Helpie_setup.exe"
        setup.parent.mkdir(parents=True, exist_ok=True)
        setup.write_bytes(b"exe")

    def test_release_bundle(self):
        with self.assertRaises(ValueError):
            verify_bundle(self.root, self.version)
        self.make_bundle()
        verify_bundle(self.root, self.version)

    def test_missing_note_3d(self):
        self.make_bundle(omit="ui/note-3d.js")
        with self.assertRaises(ValueError):
            verify_bundle(self.root, self.version)

    def test_private_state(self):
        self.make_bundle(private=True)
        with self.assertRaises(ValueError):
            verify_bundle(self.root, self.version)

    def test_version_mismatch(self):
        self.make_bundle(config_version="1.0.0")
        with self.assertRaises(ValueError):
            verify_bundle(self.root, self.version)

    def test_stale_portable_asset(self):
        self.make_bundle(stale=True)
        with self.assertRaises(ValueError):
            verify_bundle(self.root, self.version)

    def test_unsafe_archive_path(self):
        self.make_bundle(unsafe=True)
        with self.assertRaises(ValueError):
            verify_bundle(self.root, self.version)

    def test_release_workflow_gates_candidate_and_publish(self):
        workflow = (Path(__file__).resolve().parents[1] /
                    ".github/workflows/release.yml").read_text(encoding="utf-8")
        steps = re.split(r"\n      - ", workflow)

        def step_containing(command):
            matches = [index for index, step in enumerate(steps) if command in step]
            self.assertEqual(len(matches), 1, command)
            return matches[0]

        python = step_containing("python -B -m unittest discover")
        node = step_containing("node --test")
        sidecar = step_containing("python build_sidecar.py")
        rust = step_containing("cargo test --locked")
        build = step_containing("@tauri-apps/cli@2 build")
        verify = step_containing("build_exe.py --verify-bundle")
        candidate = step_containing("actions/upload-artifact")
        publish = step_containing("gh release create")
        self.assertEqual([python, node, sidecar, rust, build, verify, candidate, publish],
                         sorted([python, node, sidecar, rust, build, verify, candidate, publish]))
        for setup in ("actions/setup-python", "actions/setup-node", "dtolnay/rust-toolchain"):
            self.assertLess(step_containing(setup), python)
