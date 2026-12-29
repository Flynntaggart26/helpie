"""Short-lived viewport invalidation for an explicitly authorized window."""
from __future__ import annotations

import ctypes
from ctypes import wintypes
import threading
import time

LEASE_SECONDS = 30.0
_lock = threading.Lock()
_listener = None
_window = None
_deadline = 0.0


class _WindowsListener:
    """Observe navigation only while the authorized foreground window is relevant."""

    def __init__(self, window):
        self.window = window
        self.generation = 0
        self._done = threading.Event()
        self._ready = threading.Event()
        self._ok = False
        self._thread = threading.Thread(target=self._run, daemon=True, name="helpie-viewport")

    def start(self):
        self._thread.start()
        if not self._ready.wait(1.0) or not self._ok:
            self.stop()
            return False
        return True

    def stop(self):
        self._done.set()
        if self._thread.ident and threading.current_thread() != self._thread:
            self._thread.join(1.5)

    def rect(self):
        if not self._ok or self._done.is_set() or not self._thread.is_alive():
            return None
        try:
            user = ctypes.windll.user32
            user.GetForegroundWindow.restype = wintypes.HWND
            hwnd = self.window[0]
            if user.GetForegroundWindow() != hwnd:
                return None
            pid = wintypes.DWORD()
            user.GetWindowThreadProcessId(wintypes.HWND(hwnd), ctypes.byref(pid))
            if pid.value != self.window[1]:
                return None
            rect = wintypes.RECT()
            if not user.GetWindowRect(wintypes.HWND(hwnd), ctypes.byref(rect)):
                return None
            return (self.generation, rect.left, rect.top, rect.right, rect.bottom)
        except (AttributeError, OSError, TypeError):
            return None

    def _run(self):
        hooks, events = [], []
        user = None
        try:
            user = ctypes.WinDLL("user32", use_last_error=True)
            kernel = ctypes.WinDLL("kernel32", use_last_error=True)
            result_type = ctypes.c_ssize_t
            callback_type = ctypes.WINFUNCTYPE(result_type, ctypes.c_int, wintypes.WPARAM, wintypes.LPARAM)
            user.CallNextHookEx.argtypes = [wintypes.HANDLE, ctypes.c_int, wintypes.WPARAM, wintypes.LPARAM]
            user.CallNextHookEx.restype = result_type
            user.SetWindowsHookExW.argtypes = [ctypes.c_int, callback_type, wintypes.HINSTANCE, wintypes.DWORD]
            user.SetWindowsHookExW.restype = wintypes.HANDLE
            user.UnhookWindowsHookEx.argtypes = [wintypes.HANDLE]
            kernel.GetModuleHandleW.argtypes = [wintypes.LPCWSTR]
            kernel.GetModuleHandleW.restype = wintypes.HMODULE
            user.GetForegroundWindow.restype = wintypes.HWND
            user.GetAncestor.argtypes = [wintypes.HWND, wintypes.UINT]
            user.GetAncestor.restype = wintypes.HWND
            event_type = ctypes.WINFUNCTYPE(None, wintypes.HANDLE, wintypes.DWORD, wintypes.HWND,
                                            wintypes.LONG, wintypes.LONG, wintypes.DWORD, wintypes.DWORD)
            user.SetWinEventHook.argtypes = [wintypes.DWORD, wintypes.DWORD, wintypes.HMODULE,
                                            event_type, wintypes.DWORD, wintypes.DWORD, wintypes.DWORD]
            user.SetWinEventHook.restype = wintypes.HANDLE
            user.UnhookWinEvent.argtypes = [wintypes.HANDLE]
            hwnd, pid = self.window

            def relevant():
                if self._done.is_set() or user.GetForegroundWindow() != hwnd:
                    return False
                owner = wintypes.DWORD()
                user.GetWindowThreadProcessId(wintypes.HWND(hwnd), ctypes.byref(owner))
                return owner.value == pid

            @event_type
            def accessibility(hook, event, target, object_id, child_id, thread_id, timestamp):
                if relevant() and target and user.GetAncestor(target, 2) == hwnd:
                    if event in (0x0003, 0x0012, 0x0013, 0x8005) or object_id in (0, -4):
                        self.generation += 1

            class KeyboardData(ctypes.Structure):
                _fields_ = [("vkCode", wintypes.DWORD), ("scanCode", wintypes.DWORD),
                            ("flags", wintypes.DWORD), ("time", wintypes.DWORD),
                            ("extra", ctypes.c_size_t)]

            @callback_type
            def mouse(code, message, data):
                if code >= 0 and relevant() and message in (0x020A, 0x020E):
                    self.generation += 1
                return user.CallNextHookEx(None, code, message, data)

            @callback_type
            def keyboard(code, message, data):
                # Read navigation keys only for this authorized foreground window.
                if code >= 0 and relevant() and message in (0x0100, 0x0104):
                    key = ctypes.cast(data, ctypes.POINTER(KeyboardData)).contents.vkCode
                    ctrl = bool(user.GetAsyncKeyState(0x11) & 0x8000)
                    if key in (0x21, 0x22, 0x23, 0x24, 0x25, 0x26, 0x27, 0x28, 0x6B, 0x6D) or (
                            ctrl and key in (0xBB, 0xBD, 0x30, 0x60, 0x20)):
                        self.generation += 1
                return user.CallNextHookEx(None, code, message, data)

            if self._done.is_set() or not relevant():
                return
            module = kernel.GetModuleHandleW(None)
            for kind, callback in ((14, mouse), (13, keyboard)):
                hook = user.SetWindowsHookExW(kind, callback, module, 0)
                if not hook:
                    return
                hooks.append(hook)
            for event in (0x0003, 0x0012, 0x0013, 0x8005, 0x800B, 0x800E):
                # Accessibility events are restricted to the selected process.
                hook = user.SetWinEventHook(event, event, None, accessibility, pid, 0, 0)
                if not hook:
                    return
                events.append(hook)
            self._ok = True
            self._ready.set()
            deadline = time.monotonic() + LEASE_SECONDS
            message = wintypes.MSG()
            while not self._done.is_set() and time.monotonic() < deadline:
                while user.PeekMessageW(ctypes.byref(message), None, 0, 0, 1):
                    user.TranslateMessage(ctypes.byref(message))
                    user.DispatchMessageW(ctypes.byref(message))
                self._done.wait(0.02)
        except (AttributeError, OSError, TypeError):
            pass
        finally:
            self._ok = False
            self._ready.set()
            if user:
                for hook in reversed(events):
                    try:
                        user.UnhookWinEvent(hook)
                    except (AttributeError, OSError):
                        pass
                for hook in reversed(hooks):
                    try:
                        user.UnhookWindowsHookEx(hook)
                    except (AttributeError, OSError):
                        pass


def _make_listener(window):
    return _WindowsListener(window)


def stop():
    """Revoke the lease and unhook, including on consent removal or shutdown."""
    global _listener, _window, _deadline
    with _lock:
        listener, _listener, _window, _deadline = _listener, None, None, 0.0
        if listener:
            listener.stop()


def stamp(window, *, begin=False, authorized=None):
    """Only an authorized capture may begin a lease. Polling never starts one."""
    global _listener, _window, _deadline
    if not isinstance(window, (tuple, list)) or len(window) != 2 or not all(
            type(v) is int and v > 0 for v in window):
        return None
    window = tuple(window)
    with _lock:
        if begin:
            if authorized is not None and not authorized():
                return None
            if _listener:
                _listener.stop()
            _listener, _window, _deadline = None, None, 0.0
            listener = _make_listener(window)
            if not listener.start():
                return None
            if authorized is not None and not authorized():
                listener.stop()
                return None
            _listener, _window, _deadline = listener, window, time.monotonic() + LEASE_SECONDS
        if not _listener:
            return None
        viewport = None
        if _window == window and time.monotonic() < _deadline:
            viewport = _listener.rect()
        if viewport is None:
            # A lost or changed window requires a fresh authorized capture.
            listener, _listener, _window, _deadline = _listener, None, None, 0.0
            listener.stop()
        return viewport


def matches(window, expected):
    """An unavailable viewport can never establish continuity."""
    return expected is not None and stamp(window) == expected
