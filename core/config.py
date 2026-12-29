"""Settings load/save (the API key is encrypted with Windows DPAPI)."""
from __future__ import annotations

import json
import os
import sys
import tempfile
import threading
import time
from pathlib import Path

from teaching_profile import normalize as normalize_teaching

try:  # Use a distinct name so third-party libraries can import stdlib secrets.
    import dpapi_secrets as dpapi
except Exception:  # pragma: no cover
    dpapi = None


def _app_dir() -> Path:
    """Where the bundled read-only assets (ui/, plugins/, VERSION) live."""
    if getattr(sys, "frozen", False):
        # PyInstaller onefile unpacks into _MEIPASS; onedir puts assets next to the exe.
        base = getattr(sys, "_MEIPASS", None)
        return Path(base) if base else Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent.parent


def _data_dir() -> Path:
    """Writable location for settings, history and the API key.

    Installed builds live under Program Files, which is read-only, so user data
    goes to %APPDATA%\\Helpie. A HELPIE_DATA_DIR override wins over everything.
    """
    override = os.environ.get("HELPIE_DATA_DIR", "").strip()
    if override:
        return Path(override)
    if getattr(sys, "frozen", False):
        base = os.environ.get("APPDATA") or str(Path.home())
        return Path(base) / "Helpie"
    return APP_DIR / "data"


APP_DIR = _app_dir()
DATA_DIR = _data_dir()
SETTINGS_PATH = DATA_DIR / "settings.json"
NOTES_PATH = DATA_DIR / "notes.md"
PORT_PATH = DATA_DIR / "port.txt"
_WRITE_LOCK = threading.RLock()
_CREDENTIAL_FIELDS = ("api_key", "openai_key", "wake_word_access_key", "groq_speech_key")


def atomic_json(path: Path, value: dict | list) -> None:
    """Replace a JSON file only after its complete contents reach the OS."""
    with _WRITE_LOCK:
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary = None
        try:
            with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent,
                                             prefix=path.name + ".", suffix=".tmp",
                                             delete=False) as stream:
                temporary = Path(stream.name)
                json.dump(value, stream, ensure_ascii=False, indent=2)
                stream.flush()
                os.fsync(stream.fileno())
            # Windows scanners and sync clients can briefly hold the destination.
            for attempt in range(5):
                try:
                    os.replace(temporary, path)
                    break
                except PermissionError:
                    if attempt == 4:
                        raise
                    time.sleep(0.01 * (2 ** attempt))
        finally:
            if temporary is not None:
                temporary.unlink(missing_ok=True)


def _validate_json_file(path: Path, expected: type):
    """Keep unreadable or malformed existing data available for recovery."""
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return
    except (ValueError, UnicodeError) as exc:
        raise OSError("Existing JSON is invalid; it was not overwritten.") from exc
    if not isinstance(raw, expected):
        raise OSError("Existing JSON has an unexpected format; it was not overwritten.")
    return raw

DEFAULTS = {
    "teaching_v1": normalize_teaching({}),
    "user_name": "",
    "provider": "gemini",
    "api_key": "",
    "api_key_env_disabled": False,
    "model": "gemini-flash-latest",
    "voice": "en-US-AriaNeural",
    "rate": "+0%",
    "volume": 0.9,
    "mic_index": None,
    "language": "en-US",
    "cloud_speech_consent": False,
    "groq_speech_consent": False,
    "groq_speech_key": "",
    "cloud_tts_consent": False,
    "screen_context_consent": False,
    "companion_live_view_consent": False,
    "lesson_memory_consent": False,
    "suggest_next": False,
    "screen_capture_target": "picker",
    "screen_capture_target_id": "",
    "screen_capture_region": None,
    "wake_word": False,
    "wake_word_access_key": "",
    "hotkey": "ctrl+h",
    "auto_listen": True,
    "continuous": True,
    "background_apps": True,
    "auto_turns": 3,
    "city": "",
    "check_updates": True,
    "window": {"x": None, "y": None},
    "first_run": True,
    "theme": "dark",
    "ollama_url": "http://localhost:11434",
    "ollama_model": "llama3.2",
    "ollama_auto_start": False,
    "openai_url": "",
    "openai_key": "",
    "openai_model": "",
}


def _merge(base: dict, extra: dict) -> dict:
    out = dict(base)
    for key, value in (extra or {}).items():
        if isinstance(value, dict) and isinstance(out.get(key), dict):
            out[key] = _merge(out[key], value)
        else:
            out[key] = value
    return out


def load() -> dict:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    cfg = dict(DEFAULTS)
    raw: dict = {}
    if SETTINGS_PATH.exists():
        try:
            raw = json.loads(SETTINGS_PATH.read_text(encoding="utf-8"))
            if not isinstance(raw, dict):
                raw = {}
            cfg = _merge(cfg, raw)
        except (ValueError, OSError):
            raw = {}

    cfg["teaching_v1"] = normalize_teaching(cfg.get("teaching_v1"))
    cfg["ollama_auto_start"] = cfg.get("ollama_auto_start") is True
    legacy_plaintext = []
    for field in _CREDENTIAL_FIELDS:
        encrypted = str(raw.get(f"{field}_enc") or "")
        plaintext = str(raw.get(field) or "")
        if encrypted:
            decrypted = dpapi.unprotect(encrypted) if dpapi else ""
            cfg[field] = decrypted
        elif plaintext:
            cfg[field] = plaintext
            legacy_plaintext.append(field)

    # Migrate old plaintext settings. If DPAPI is unavailable or fails, erase
    # the plaintext from disk and require the user to enter the key again.
    if legacy_plaintext:
        try:
            save(cfg)
        except (OSError, RuntimeError) as exc:
            for field in legacy_plaintext:
                cfg[field] = ""
            for field in _CREDENTIAL_FIELDS:
                raw.pop(field, None)
            # Remove legacy plaintext after a protection failure when storage
            # is available. Preserve the original on an I/O failure.
            if isinstance(exc, RuntimeError):
                try:
                    with _WRITE_LOCK:
                        _validate_json_file(SETTINGS_PATH, dict)
                        atomic_json(SETTINGS_PATH, raw)
                except OSError:
                    pass

    if not cfg.get("api_key") and not cfg.get("api_key_env_disabled", False):
        cfg["api_key"] = os.environ.get("GEMINI_API_KEY", "") or os.environ.get("HELPIE_API_KEY", "")
    return cfg


def save(cfg: dict) -> None:
    with _WRITE_LOCK:
        _validate_json_file(SETTINGS_PATH, dict)
        _save_locked(cfg)


def _save_locked(cfg: dict) -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    clean = dict(cfg)
    clean["teaching_v1"] = normalize_teaching(clean.get("teaching_v1"))
    clean.pop("_mics", None)
    clean.pop("_has_key", None)
    clean.pop("key_hint", None)

    for field in _CREDENTIAL_FIELDS:
        key = str(clean.pop(field, "") or "").strip()
        encrypted_field = f"{field}_enc"
        if key:
            token = dpapi.protect(key) if dpapi else ""
            if not token:
                raise RuntimeError(f"Could not securely protect {field}; the key was not saved.")
            clean[encrypted_field] = token
        else:
            clean.pop(encrypted_field, None)

    atomic_json(SETTINGS_PATH, clean)


def protect_secret(value: str) -> str:
    """Protect a credential with the current Windows user's DPAPI key."""
    if not value:
        return ""
    token = dpapi.protect(value) if dpapi else ""
    if not token:
        raise RuntimeError("Windows could not securely protect this credential; it was not saved.")
    return token


def unprotect_secret(token: str) -> str:
    """Decrypt a credential protected for the current Windows user."""
    return dpapi.unprotect(token) if token and dpapi else ""


def notes_path() -> Path:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    return NOTES_PATH
