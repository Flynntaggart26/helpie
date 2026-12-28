"""Build Helpie as a standalone Windows .exe using PyInstaller.

Usage:
    python build_exe.py

Output: dist/Helpie/Helpie.exe
"""
import importlib.util
import os
import subprocess
import sys
import tempfile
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

    # Add data files
    for src, dst in DATA_FILES:
        src_path = ROOT / src
        if not src_path.is_file():
            raise FileNotFoundError(f"Missing runtime asset: {src_path}")
        cmd.extend(["--add-data", f"{src_path};{dst}"])

    # Only package reviewed plugin source and manifests. Never copy runtime
    # state such as clipboard history or per-user plugin settings from source.
    for plugin_id in sorted(REVIEWED_BUNDLED_PLUGINS):
        for filename in PLUGIN_RUNTIME_FILES:
            src_path = ROOT / "plugins" / plugin_id / filename
            if not src_path.is_file():
                raise FileNotFoundError(f"Missing bundled plugin file: {src_path}")
            cmd.extend(["--add-data", f"{src_path};plugins/{plugin_id}"])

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
    build()
