"""Bridge between the Python backend and the Tauri shell.

When Helpie runs inside the Tauri desktop shell, window control (show the full
app, pop the companion, show the overlay, quit) is owned by Rust. The shell exposes a tiny
localhost control endpoint and passes its port to us through the
``HELPIE_CONTROL_PORT`` environment variable.

Everything here degrades to a no-op when Helpie runs the old way
(``python helpie.py`` opening an Edge/Chrome app window), so both modes work.
"""
from __future__ import annotations

import os
import threading
import time
from contextlib import contextmanager
from http.client import HTTPConnection
from pathlib import Path

try:  # imported from the app root in helpie.py, from core/ in server.py
    import config
except Exception:  # pragma: no cover
    config = None


@contextmanager
def _local_http(port: int, path: str, token: str, timeout: float, *,
                method: str = "GET", generation: str | None = None):
    """Connect directly to the shell over loopback without proxies or redirects."""
    connection = HTTPConnection("127.0.0.1", port, timeout=timeout)
    headers = {"X-Helpie-Control-Token": token}
    if generation is not None:
        headers["X-Helpie-Capture-Generation"] = generation
    try:
        connection.request(method, "/" + path, body=b"" if method == "POST" else None,
                           headers=headers)
        response = connection.getresponse()
        try:
            yield response
        finally:
            response.close()
    finally:
        connection.close()


def _read_port_file() -> str:
    if config is None:
        return ""
    try:
        return (Path(config.DATA_DIR) / "control_port.txt").read_text(encoding="utf-8").strip()
    except OSError:
        return ""


def control_port() -> int | None:
    """Port of the Tauri control endpoint, or None when not running in the shell."""
    raw = os.environ.get("HELPIE_CONTROL_PORT", "").strip() or _read_port_file()
    if not raw:
        return None
    try:
        port = int(raw)
    except (TypeError, ValueError):
        return None
    return port if 0 < port < 65536 else None


def available() -> bool:
    """True when a Tauri shell is driving the windows."""
    return control_port() is not None or os.environ.get("HELPIE_NO_BROWSER") == "1"


def request(action: str, timeout: float = 2.5) -> bool:
    """Ask the shell to perform a window action (full, focus, companion, quit).

    Returns False if no shell is listening, so callers can fall back to opening
    a browser window themselves.
    """
    port = control_port()
    token = os.environ.get("HELPIE_CONTROL_TOKEN", "").strip()
    if port is None or not token:
        return False
    try:
        with _local_http(port, action, token, timeout) as response:
            return 200 <= int(response.status) < 300
    except Exception:
        return False


def capture_one_frame(timeout: float = 300.0) -> tuple[bool, tuple[bytes, str] | None] | None:
    """Request one native WGC frame from the Tauri shell.

    ``None`` means no authenticated shell is configured, so the caller may use
    the legacy development capture path. ``(True, None)`` means the shell
    handled the request but capture was canceled or unavailable; callers must
    not fall back to a broader desktop grab in that case.
    """
    port = control_port()
    token = os.environ.get("HELPIE_CONTROL_TOKEN", "").strip()
    if port is None or not token:
        if os.environ.get("HELPIE_NO_BROWSER") == "1":
            return True, None
        return None

    try:
        with _local_http(port, "capture", token, timeout, method="POST") as response:
            if response.status == 204:
                return True, None
            if response.status != 200 or response.headers.get_content_type() != "image/png":
                return True, None
            image = response.read(128 * 1024 * 1024 + 1)
            if len(image) > 128 * 1024 * 1024 or not image.startswith(b"\x89PNG\r\n\x1a\n"):
                return True, None
            target = response.headers.get("X-Helpie-Capture-Target", "")[:200]
            return True, (image, target)
    except Exception:
        # The shell was configured for this run; fail closed instead of taking
        # an unconsented Pillow desktop screenshot after a transport failure.
        return True, None


MAX_CAPTURE_BYTES = 40 * 1024 * 1024
_capture_lock = threading.Lock()
_capture_generation = 0
_capture_blocked = False


def _native_capture_generation(port: int, token: str, timeout: float) -> str | None:
    try:
        with _local_http(port, "capture-status", token, timeout) as response:
            value = response.headers.get("X-Helpie-Capture-Generation", "")
            return value if response.status == 200 and value.isascii() and value.isdecimal() and int(value) < 2**64 else None
    except Exception:
        return None


def capture_primary_once(timeout: float = 5.0) -> tuple[bytes, dict] | None:
    """Request exactly one primary-display frame from the authenticated shell.

    Call only for a consented explicit screen request or a verified selection.
    A failed request is never retried and never falls back to another capture.
    """
    deadline = time.monotonic() + max(0.1, min(timeout, 10.0))
    with _capture_lock:
        if _capture_blocked:
            return None
        local_generation = _capture_generation
    port = control_port()
    token = os.environ.get("HELPIE_CONTROL_TOKEN", "").strip()
    if port is None or not token:
        return None
    generation = _native_capture_generation(port, token, max(0.01, deadline - time.monotonic()))
    with _capture_lock:
        if generation is None or _capture_blocked or local_generation != _capture_generation:
            return None
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        return None
    try:
        with _local_http(port, "capture-primary-once", token, remaining,
                         method="POST", generation=generation) as response:
            if response.status != 200 or response.headers.get_content_type() != "image/png":
                return None
            length = int(response.headers.get("Content-Length", "0"))
            if not 8 <= length <= MAX_CAPTURE_BYTES:
                return None
            image = response.read(MAX_CAPTURE_BYTES + 1)
            if len(image) != length or not image.startswith(b"\x89PNG\r\n\x1a\n"):
                return None
            with _capture_lock:
                if _capture_blocked or local_generation != _capture_generation:
                    return None
            return image, {
                "captured_at_ms": response.headers.get("X-Helpie-Captured-At", ""),
                "target": response.headers.get("X-Helpie-Capture-Target", "Primary display")[:200],
            }
    except Exception:
        return None


def start_live_capture(timeout: float = 2.5) -> bool:
    """Legacy compatibility. Continuous capture is unavailable."""
    return False


def stop_live_capture(timeout: float = 2.5) -> bool:
    """Cancel an in-flight one-shot capture when consent is revoked."""
    global _capture_generation, _capture_blocked
    with _capture_lock:
        _capture_generation += 1
        port = control_port()
        token = os.environ.get("HELPIE_CONTROL_TOKEN", "").strip()
        if port is None or not token:
            return False
        _capture_blocked = True
        generation = _native_capture_generation(port, token, timeout)
        if generation is None:
            return False
        try:
            with _local_http(port, "capture-stop", token, timeout,
                             method="POST", generation=generation) as response:
                _capture_blocked = response.status != 200
        except Exception:
            pass
        return not _capture_blocked


def live_capture_status(timeout: float = 2.5) -> dict | None:
    """Read companion availability without starting capture or returning pixels."""
    port = control_port()
    token = os.environ.get("HELPIE_CONTROL_TOKEN", "").strip()
    if port is None or not token:
        return None
    try:
        with _local_http(port, "capture-status", token, timeout) as response:
            if response.status != 200:
                return None
            return {
                "companion_active": response.headers.get("X-Helpie-Companion-Active") == "yes",
                "active": False,
                "frame_ready": False,
                "target": "",
                "captured_at_ms": "",
            }
    except Exception:
        return None


def capture_latest_frame(timeout: float = 3.0, *, fresh: bool = False, buffered: bool = False):
    """Legacy passive callers cannot capture. Use capture_primary_once explicitly."""
    return None
