"""Build Helpie as a standalone Windows .exe using PyInstaller.

Usage:
    python build_exe.py

Output: dist/Helpie/Helpie.exe
"""
from __future__ import annotations

import importlib.util
import json
import os
import re
import stat
import subprocess
import sys
import tempfile
import tomllib
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / "core"))
from plugin_policy import PLUGIN_RUNTIME_FILES, REVIEWED_BUNDLED_PLUGINS  # noqa: E402

PRIVATE_STATE_NAMES = frozenset({
    "settings.json", "history.json", "memory.json", "notes.md",
    "audit.jsonl", "reminders.json", "routines.json", "port.txt",
    "cookies", "login data", "web data", "local state", "history",
    "network action predictor",
})


def assert_no_local_state(package_dir: Path) -> None:
    """Fail a build if known per-user state leaked into its package tree."""
    package_dir = package_dir.resolve()
    for path in package_dir.rglob("*"):
        if not path.is_file():
            continue
        relative = path.relative_to(package_dir)
        parts_lower = tuple(part.lower() for part in relative.parts)
        if (path.name.lower() in PRIVATE_STATE_NAMES and "data" in parts_lower
                and parts_lower.index("data") <= 1):
            raise RuntimeError(f"Refusing package with local state: {relative}")
        if (path.name.lower() in {"history.json", "settings.json"}
                and "plugins" in relative.parts):
            raise RuntimeError(f"Refusing package with plugin runtime state: {relative}")


def assert_porcupine_data(package_dir: Path) -> None:
    """Require the model and Windows keywords used by the wake-word listener."""
    root = package_dir / "_internal" / "pvporcupine"
    for relative in (
        "lib/common/porcupine_params.pv",
        "resources/keyword_files/windows/jarvis_windows.ppn",
        "resources/keyword_files/windows/computer_windows.ppn",
    ):
        path = root / relative
        if not path.is_file() or path.stat().st_size == 0:
            raise RuntimeError(f"Missing Porcupine runtime data: {relative}")

# Hidden imports that PyInstaller might miss
HIDDEN_IMPORTS = [
    "config",
    "actions",
    "desktop_inspection",
    "scroll_anchor",
    "brain",
    "llm",
    "documents",
    "memory",
    "voice",
    "reminders",
    "notify",
    "dpapi_secrets",
    "autostart",
    "updater",
    "wintools",
    "plugins",
    "routines",
    "audit",
    "history",
    "clipboard",
    "pyaudio",
    "speech_recognition",
    "edge_tts",
    "pygame",
    "pygame.mixer",
    "comtypes",
    "comtypes.client",
    "pycaw",
    "pycaw.pycaw",
    "keyboard",
    "requests",
    "PIL",
    "PIL.ImageGrab",
    "pypdf",
    "psutil",
    "jsonschema",
    "winreg",
    "ctypes",
    "ctypes.wintypes",
    "http.server",
    "threading",
    "urllib.request",
    "urllib.parse",
    "zipfile",
    "tempfile",
    "subprocess",
    "webbrowser",
]

# Runtime assets are enumerated so caches and local state cannot be copied
# from the source directories into either package format.
CORE_RUNTIME_FILES = (
    "action_policy.py", "actions.py", "approval_drafts.py", "audit.py",
    "autostart.py", "brain.py", "clipboard.py", "config.py",
    "desktop_guard.py", "desktop_inspection.py", "desktop_plan.py", "dictation.py", "documents.py", "dpapi_secrets.py",
    "file_review.py", "focus_question.py", "focus_target.py", "history.py", "lesson_recall.py", "lesson_session.py", "llm.py", "memory.py", "notify.py",
    "plugin_policy.py", "plugin_schema.json", "plugin_state.py", "plugins.py",
    "ptt_shortcut.py", "recall_links.py", "recycle_broker.py", "reminders.py", "routines.py", "screen_grounding.py",
    "scribble.py", "scroll_anchor.py", "server.py", "shell.py", "speech_sync.py", "suggestion_policy.py", "updater.py",
    "geometry_steps.py", "math_teaching.py", "teaching_profile.py", "note_scene.py", "scene_budget.py", "visual_notes.py", "voice.py",
    "viewport_guard.py", "windows_file_identity.py", "wintools.py",
)
UI_RUNTIME_FILES = (
    "profile-preview.js",
    "desktop-progress.js",
    "suggestion-view.js",
    "geometry-plot.js",
    "index.html", "style.css", "app.js", "geometry-edit.js", "note-pdf.js", "note-svg.js", "note-card.js", "note-3d.js", "note-2d.js", "scene-view.js", "focus-marks.js", "lesson-controls.js",
)

# Data files to include (source -> dest in bundle)
DATA_FILES = [
    ("VERSION", "."),
    *((f"ui/{name}", "ui") for name in UI_RUNTIME_FILES),
    *((f"core/{name}", "core") for name in CORE_RUNTIME_FILES),
    ("basla.bat", "."),
    ("requirements.txt", "."),
    (".env.example", "."),
]


def _archive_files(archive: zipfile.ZipFile) -> set[str]:
    """Validate archive paths and reject private state before reading contents."""
    files: set[str] = set()
    seen: set[str] = set()
    for entry in archive.infolist():
        name = entry.filename
        parts = name.rstrip("/").split("/")
        if (not parts or any(part in {"", ".", ".."} or "\\" in part or ":" in part
                             for part in parts)
                or stat.S_ISLNK(entry.external_attr >> 16)):
            raise ValueError(f"Unsafe archive path: {name}")
        folded = "/".join(parts).casefold()
        if folded in seen:
            raise ValueError(f"Duplicate archive path: {name}")
        seen.add(folded)
        lower = [part.casefold() for part in parts]
        if (lower[0] in {".codex-local", ".codex-attachments", ".git", "data"}
                or any(lower[i] == "data" and lower[i + 1] in PRIVATE_STATE_NAMES
                       for i in range(len(lower) - 1))
                or ("plugins" in lower and lower[-1] in {"settings.json", "history.json"})
                or lower[-1] in {".env", "settings.json", "history.json", "audit.jsonl"}):
            raise ValueError(f"Private state in archive: {name}")
        if not entry.is_dir():
            files.add(name)
    return files


def _require_archive_files(archive: zipfile.ZipFile, files: set[str], required) -> None:
    for name in required:
        if name not in files or archive.getinfo(name).file_size == 0:
            raise ValueError(f"Missing or empty archive file: {name}")


def bundled_assets(data_files):
    """Yield only enumerated files that resolve inside the checkout."""
    assets = [*data_files, *((f"plugins/{plugin}/{name}", f"plugins/{plugin}")
                            for plugin in sorted(REVIEWED_BUNDLED_PLUGINS)
                            for name in PLUGIN_RUNTIME_FILES)]
    for src, dest in assets:
        path = ROOT / src
        if not path.is_file() or not path.resolve().is_relative_to(ROOT):
            raise ValueError(f"Missing or external runtime asset: {src}")
        yield path, dest


def verify_bundle(root: Path, version: str) -> None:
    """Verify the source and portable archives and installer before publication."""
    if not re.fullmatch(r"\d+\.\d+\.\d+", version):
        raise ValueError("Invalid release version")
    root = Path(root)
    source = root / f"helpie-v{version}.zip"
    portable = root / f"Helpie_{version}_x64-portable.zip"
    installers = list((root / "src-tauri/target/release/bundle/nsis").glob("*.exe"))
    if not source.is_file() or not portable.is_file() or len(installers) != 1:
        raise ValueError("Expected source, portable and exactly one NSIS installer")
    if not installers[0].stat().st_size:
        raise ValueError("Empty NSIS installer")
    runtime = [*(f"ui/{name}" for name in UI_RUNTIME_FILES),
               *(f"core/{name}" for name in CORE_RUNTIME_FILES),
               *(f"plugins/{plugin}/{name}" for plugin in sorted(REVIEWED_BUNDLED_PLUGINS)
                 for name in PLUGIN_RUNTIME_FILES)]
    try:
        with zipfile.ZipFile(source) as archive:
            files = _archive_files(archive)
            if archive.testzip() is not None:
                raise ValueError("Corrupt source archive")
            _require_archive_files(archive, files, ["VERSION", "helpie.py", "build_exe.py",
                "build_sidecar.py", "requirements.txt", "requirements-build.txt",
                "src-tauri/tauri.conf.json", "src-tauri/Cargo.toml",
                "src-tauri/Cargo.lock", *runtime])
            config = json.loads(archive.read("src-tauri/tauri.conf.json"))
            cargo = tomllib.loads(archive.read("src-tauri/Cargo.toml").decode("utf-8"))
            lock = tomllib.loads(archive.read("src-tauri/Cargo.lock").decode("utf-8"))
            packages = [p for p in lock.get("package", []) if p.get("name") == "helpie"]
            if (archive.read("VERSION").decode("utf-8-sig").strip() != version
                    or config.get("version") != version
                    or cargo.get("package", {}).get("version") != version
                    or len(packages) != 1 or packages[0].get("version") != version):
                raise ValueError("Release version mismatch")
        with zipfile.ZipFile(portable) as archive:
            files = _archive_files(archive)
            if archive.testzip() is not None:
                raise ValueError("Corrupt portable archive")
            internal = "helpie-core/_internal/"
            _require_archive_files(archive, files, ["helpie.exe", "basla.bat",
                "README-PORTABLE.txt", "helpie-core/helpie-core.exe", internal + "VERSION",
                *(internal + name for name in runtime),
                *(internal + "pvporcupine/" + name for name in (
                    "lib/common/porcupine_params.pv",
                    "resources/keyword_files/windows/jarvis_windows.ppn",
                    "resources/keyword_files/windows/computer_windows.ppn"))])
            if archive.read(internal + "VERSION").decode("utf-8-sig").strip() != version:
                raise ValueError("Portable version mismatch")
            with zipfile.ZipFile(source) as source_archive:
                for name in runtime:
                    # Windows checkouts may use CRLF while git archive uses LF.
                    bundled = archive.read(internal + name).replace(b"\r\n", b"\n")
                    source_bytes = source_archive.read(name).replace(b"\r\n", b"\n")
                    if bundled != source_bytes:
                        raise ValueError(f"Portable asset differs from source: {name}")
    except (zipfile.BadZipFile, UnicodeError, json.JSONDecodeError, tomllib.TOMLDecodeError) as exc:
        raise ValueError(f"Invalid release bundle: {exc}") from exc


def build():
    if importlib.util.find_spec("PyInstaller") is None:
        print("ERROR: PyInstaller is missing. Run: python -m pip install -r requirements-build.txt")
        sys.exit(1)
    dist_dir = Path(os.environ.get("HELPIE_BUILD_DIST_DIR", ROOT / "dist")).resolve()
    dist_dir.mkdir(parents=True, exist_ok=True)
    build_root = Path(tempfile.gettempdir()) / "helpie-exe-build"
    build_root.mkdir(parents=True, exist_ok=True)
    cmd = [
        sys.executable,
        "-m",
        "PyInstaller",
        "--name", "Helpie",
        "--onedir",
        "--windowed",
        "--noconfirm",
        "--clean",
        "--paths",
        str(ROOT / "core"),
        "--distpath",
        str(dist_dir),
        "--workpath",
        str(build_root / "work"),
        "--specpath",
        str(build_root),
    ]

    # Add hidden imports
    for imp in HIDDEN_IMPORTS:
        cmd.extend(["--hidden-import", imp])
    cmd.extend(["--collect-binaries", "pvporcupine", "--collect-data", "pvporcupine"])

    # Add only reviewed runtime assets.
    for src_path, dst in bundled_assets(DATA_FILES):
        cmd.extend(["--add-data", f"{src_path};{dst}"])

    # Collect core modules. Plugin entry files are loaded from the bundled
    # reviewed asset list above; do not collect arbitrary plugins as modules.
    cmd.extend(["--collect-submodules", "core"])

    # Entry point
    cmd.append(str(ROOT / "helpie.py"))

    print("Building Helpie.exe...")
    print(" ".join(cmd))
    result = subprocess.run(cmd, cwd=str(ROOT))
    if result.returncode != 0:
        print("Build failed!")
        sys.exit(1)
    assert_no_local_state(dist_dir / "Helpie")
    assert_porcupine_data(dist_dir / "Helpie")
    print("\nBuild successful!")
    print(f"Output: {dist_dir / 'Helpie' / 'Helpie.exe'}")


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "--verify-bundle":
        import argparse

        parser = argparse.ArgumentParser()
        parser.add_argument("--verify-bundle", type=Path, required=True)
        parser.add_argument("version")
        args = parser.parse_args()
        verify_bundle(args.verify_bundle, args.version)
        print("Release bundle verified.")
    else:
        build()
