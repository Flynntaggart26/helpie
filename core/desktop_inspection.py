"""Opt-in, read-only Windows control inspection; never clicks or types."""
from __future__ import annotations

import os
import secrets
import threading
import time
from collections import deque

MAX_WINDOWS = 50
MAX_CONTROLS = 40
MAX_VISITED = 160
WINDOW_TTL = 60.0
INSPECT_TIMEOUT = 3.0
_inspection_gate = threading.Lock()


class WindowSelections:
    def __init__(self, window_source, pid_source) -> None:
        self._windows = window_source
        self._pid = pid_source
        self._lock = threading.Lock()
        self._snapshot = {}

    def refresh(self) -> tuple[list[dict], bool]:
        with self._lock:
            generation = {}
            self._snapshot = generation
        windows = self._windows()
        expiry = time.monotonic() + WINDOW_TTL
        snapshot, result = {}, []
        for window in windows[:MAX_WINDOWS]:
            title = window.title[:200] if isinstance(window.title, str) else ""
            pid = self._pid(window.hwnd)
            if not title or not pid:
                continue
            token = secrets.token_hex(24)
            snapshot[token] = (window.hwnd, pid, window.title, expiry)
            result.append({"token": token, "title": title})
        with self._lock:
            if self._snapshot is not generation:
                raise ValueError("Window review was cancelled or replaced.")
            self._snapshot = snapshot
        return result, len(windows) > MAX_WINDOWS

    def resolve(self, token: object) -> int:
        if not isinstance(token, str) or len(token) != 48 or not token.isascii():
            raise ValueError("Invalid window selection.")
        with self._lock:
            item = self._snapshot.get(token)
        if not item or time.monotonic() >= item[3]:
            raise ValueError("Window selection expired. List windows again.")
        hwnd, pid, title, _ = item
        if self._pid(hwnd) != pid or not any(w.hwnd == hwnd and w.title == title for w in self._windows()):
            raise ValueError("The selected window changed. List windows again.")
        with self._lock:
            if self._snapshot.get(token) is not item or time.monotonic() >= item[3]:
                raise ValueError("Window selection expired. List windows again.")
        return hwnd

    def title(self, token: str) -> str:
        self.resolve(token)
        with self._lock:
            item = self._snapshot.get(token)
            if not item or time.monotonic() >= item[3]:
                raise ValueError("Window selection expired.")
            import unicodedata
            if (len(item[2]) > 200 or any(unicodedata.category(c).startswith("C")
                    or c in "\u2028\u2029" for c in item[2])):
                raise ValueError("Window title is too long to review safely.")
            title = item[2]
        if sum(w.title == title for w in self._windows()) != 1:
            raise ValueError("Window title is ambiguous.")
        return title

    def clear(self) -> None:
        with self._lock:
            self._snapshot = {}


def _inspect(hwnd: int) -> list[dict]:
    if os.name != "nt":
        raise OSError("Windows UI Automation is unavailable.")
    import comtypes
    import comtypes.client
    comtypes.CoInitializeEx(comtypes.COINIT_MULTITHREADED)
    automation = root = walker = parent = child = None
    queue = deque()
    try:
        uia = comtypes.client.GetModule("UIAutomationCore.dll")
        automation = comtypes.client.CreateObject(uia.CUIAutomation, interface=uia.IUIAutomation)
        root = automation.ElementFromHandle(hwnd)
        walker = automation.ControlViewWalker
        queue = deque([(root, 0)])
        controls, visited = [], 0
        if root.CurrentControlType == uia.UIA_ButtonControlTypeId and not root.CurrentIsPassword and root.CurrentName:
            controls.append({"name": str(root.CurrentName)[:120], "type": "button"})
        while queue and visited < MAX_VISITED and len(controls) < MAX_CONTROLS:
            parent, depth = queue.popleft()
            if depth >= 6:
                continue
            child = walker.GetFirstChildElement(parent)
            while child and visited < MAX_VISITED and len(controls) < MAX_CONTROLS:
                visited += 1
                try:
                    if (child.CurrentControlType == uia.UIA_ButtonControlTypeId
                            and not child.CurrentIsPassword and child.CurrentName):
                        controls.append({"name": str(child.CurrentName)[:120], "type": "button"})
                    queue.append((child, depth + 1))
                    child = walker.GetNextSiblingElement(child)
                except Exception:
                    break
        return controls
    finally:
        # Release apartment-bound interfaces before uninitializing COM.
        queue.clear()
        automation = root = walker = parent = child = None
        comtypes.CoUninitialize()


def inspect_window(hwnd: int) -> list[dict]:
    """Run one read-only inspection at a time; fail closed on timeout."""
    if os.name == "nt":
        # Importing comtypes initializes COM on the importing thread. Do it
        # here so the worker can explicitly initialize its own MTA apartment.
        try:
            import comtypes.client  # noqa: F401
        except Exception as exc:
            raise RuntimeError("Windows UI Automation is unavailable.") from exc
    if not _inspection_gate.acquire(blocking=False):
        raise RuntimeError("A window inspection is already running.")
    result, errors = [], []
    def worker() -> None:
        try:
            result.extend(_inspect(hwnd))
        except Exception as exc:
            errors.append(exc)
        finally:
            _inspection_gate.release()
    thread = threading.Thread(target=worker, daemon=True, name="helpie-window-inspection")
    try:
        thread.start()
    except Exception:
        _inspection_gate.release()
        raise
    thread.join(INSPECT_TIMEOUT)
    if thread.is_alive():
        raise TimeoutError("Window inspection timed out.")
    if errors:
        raise RuntimeError("Window inspection failed.") from errors[0]
    return result

# Actions use UI Automation patterns on a reviewed element. No physical pointer
# movement, keyboard injection, or focus changes are performed.
class ActionUncertain(RuntimeError):
    """The provider may have acted before returning an error."""


def _plan_field(hwnd: int, name: str, value: str | None, stop: threading.Event, timeout=INSPECT_TIMEOUT):
    """Read one exact, focused, editable document field on its COM worker."""
    def read(uia, automation, root, cancelled):
        focused = automation.GetFocusedElement()
        matches = []
        for element in _elements(uia, automation, root):
            identity = _identity(element, uia)
            if identity and identity[1:] == ("insert", name):
                matches.append((element, identity))
        if len(matches) != 1:
            raise ValueError("The document field is unavailable or ambiguous.")
        element, identity = matches[0]
        if not automation.CompareElements(element, focused):
            raise ValueError("The document field is not focused.")
        pattern = element.GetCurrentPattern(uia.UIA_ValuePatternId).QueryInterface(
            uia.IUIAutomationValuePattern)
        if cancelled.is_set() or pattern.CurrentIsReadOnly:
            raise ValueError("The document field changed.")
        observed = pattern.CurrentValue
        if value is None:
            return identity, observed if isinstance(observed, str) else None
        if observed != value:
            return None
        return identity
    return _run_uia(hwnd, read, stop, timeout=timeout)


class DesktopPlanAdapter:
    """Resolve exact Windows targets and dispatch only the three reviewed operations."""
    def __init__(self, actions):
        self.actions = actions

    def _window(self, title):
        matches = [w for w in self.actions.list_windows() if w.title == title]
        if len(matches) != 1:
            raise ValueError("The exact window is unavailable or ambiguous.")
        hwnd = matches[0].hwnd
        pid = self.actions._window_pid(hwnd)
        if not hwnd or not pid:
            raise ValueError("Window identity is unavailable.")
        return hwnd, pid, title

    def _process(self, app):
        key = self.actions.resolve_app(app)
        proc = self.actions.APPS[key].get("proc") if key else None
        if not proc:
            raise ValueError("Application identity is unavailable.")
        return proc.lower()

    def draft_ready(self, step, previous):
        """Allow a user-driven focus handoff only to the same verified window."""
        if not previous or previous[0].name != "verify_window":
            raise ValueError("Window verification required.")
        window = self._window(step.argument("window"))
        if window != previous[1]:
            raise ValueError("Verified window changed.")
        return _foreground_window() == window[0]

    def read(self, step, previous):
        if step.name == "open_app":
            return self._process(step.argument("app")), _foreground_window()
        if step.name == "verify_window":
            window = self._window(step.argument("name"))
            if previous and previous[0].name == "open_app":
                if self.actions._process_name(window[1]) != previous[1][0]:
                    raise ValueError("The window does not belong to the requested app.")
            return window
        if step.name == "draft_text":
            if not previous or previous[0].name != "verify_window":
                raise ValueError("A verified window is required.")
            window = self._window(step.argument("window"))
            if window != previous[1] or _foreground_window() != window[0]:
                raise ValueError("The verified window is no longer focused.")
            field = _plan_field(window[0], step.argument("field"), "", threading.Event())
            if field is None:
                raise ValueError("The document field is not empty.")
            return window, field
        raise ValueError("Unsupported desktop step.")

    def execute(self, step, snapshot, stop):
        if stop.is_set():
            raise ValueError("Desktop task stopped.")
        if step.name == "open_app":
            if not self.actions.open_desktop_app(step.argument("app")):
                raise ValueError("Application launch failed.")
            return True
        if step.name == "verify_window":
            if self._window(step.argument("name")) != snapshot or stop.is_set():
                raise ValueError("Window changed or task stopped.")
            return True
        if step.name == "draft_text":
            window, identity = snapshot
            def valid_window():
                try:
                    return (not stop.is_set() and self._window(window[2]) == window
                            and _foreground_window() == window[0])
                except Exception:
                    return False
            if not valid_window() or stop.is_set():
                raise ValueError("Window changed.")
            return perform_control(window[0], identity, step.argument("text"), valid_window, stop)
        raise ValueError("Unsupported desktop step.")

    def read_result(self, step, snapshot, deadline, stop):
        """Read the same focused field without exposing its contents to audit."""
        window, identity = snapshot
        if (stop.is_set() or self._window(window[2]) != window
                or _foreground_window() != window[0]):
            return None
        timeout = min(INSPECT_TIMEOUT, max(0, deadline - time.monotonic()))
        if timeout <= 0:
            return None
        field = _plan_field(window[0], step.argument("field"), None, stop, timeout=timeout)
        if not field or field[0] != identity or stop.is_set():
            return None
        if self._window(window[2]) != window or _foreground_window() != window[0]:
            return None
        return field[1]

    def verify(self, step, snapshot, result, deadline=None, stop=None):
        if step.name == "open_app":
            return any(self.actions._process_name(self.actions._window_pid(w.hwnd)) == snapshot[0]
                       for w in self.actions.list_windows())
        if step.name == "verify_window":
            return self._window(step.argument("name")) == snapshot
        if step.name == "draft_text":
            window, identity = snapshot
            if self._window(window[2]) != window or _foreground_window() != window[0]:
                return False
            timeout = INSPECT_TIMEOUT if deadline is None else min(
                INSPECT_TIMEOUT, max(0, deadline - time.monotonic()))
            if timeout <= 0:
                return False
            return _plan_field(window[0], step.argument("field"), step.argument("text"),
                               stop or threading.Event(), timeout=timeout) == identity
        return False


def _uia_operation(hwnd: int, operation, cancelled: threading.Event):
    if os.name != "nt":
        raise RuntimeError("Windows UI Automation is unavailable.")
    import comtypes
    import comtypes.client
    comtypes.CoInitializeEx(comtypes.COINIT_MULTITHREADED)
    try:
        uia = comtypes.client.GetModule("UIAutomationCore.dll")
        automation = comtypes.client.CreateObject(uia.CUIAutomation, interface=uia.IUIAutomation)
        root = automation.ElementFromHandle(hwnd)
        return operation(uia, automation, root, cancelled)
    finally:
        # COM references are released on the worker before apartment teardown.
        root = automation = None
        comtypes.CoUninitialize()


def _run_uia(hwnd: int, operation, cancelled: threading.Event, guard_input: bool = False,
             timeout: float = INSPECT_TIMEOUT):
    if os.name == "nt":
        import comtypes.client  # initialize the importing thread before the worker
    input_stamp = _last_input_tick() if guard_input else None
    if not _inspection_gate.acquire(blocking=False):
        raise RuntimeError("Window automation is busy.")
    result, errors = [], []
    def worker():
        try:
            if not cancelled.is_set():
                result.append(_uia_operation(hwnd, operation, cancelled))
        except Exception as exc:
            errors.append(exc)
        finally:
            _inspection_gate.release()
    thread = threading.Thread(target=worker, daemon=True, name="helpie-window-action")
    try:
        thread.start()
    except Exception:
        _inspection_gate.release()
        raise
    deadline = time.monotonic() + timeout
    try:
        while thread.is_alive() and time.monotonic() < deadline:
            thread.join(min(0.02, max(0, deadline - time.monotonic())))
            if guard_input and thread.is_alive():
                if _last_input_tick() != input_stamp or _foreground_window() != hwnd or escape_pressed():
                    cancelled.set()
    except Exception:
        cancelled.set()
        raise
    if thread.is_alive():
        cancelled.set()
        raise TimeoutError("Automation timed out; the result may be unknown.")
    if errors and isinstance(errors[0], ActionUncertain):
        raise errors[0]
    if errors:
        raise RuntimeError("Window automation failed.") from errors[0]
    if not result:
        raise ValueError("Action cancelled.")
    return result[0]


def _elements(uia, automation, root):
    walker = automation.ControlViewWalker
    queue = deque([(root, 0)])
    visited = 0
    while queue and visited < MAX_VISITED:
        element, depth = queue.popleft()
        visited += 1
        # Caption buttons can close or alter the entire window. They belong
        # to the window frame, outside the reviewed application's controls.
        if element.CurrentControlType == getattr(uia, "UIA_TitleBarControlTypeId", 50037):
            continue
        yield element
        if depth >= 6:
            continue
        child = walker.GetFirstChildElement(element)
        while child and visited + len(queue) < MAX_VISITED:
            queue.append((child, depth + 1))
            child = walker.GetNextSiblingElement(child)


def _identity(element, uia):
    if element.CurrentIsPassword or not element.CurrentIsEnabled or element.CurrentIsOffscreen:
        return None
    kind = {uia.UIA_ButtonControlTypeId: "click", uia.UIA_EditControlTypeId: "insert"}.get(element.CurrentControlType)
    name = str(element.CurrentName or "")
    import unicodedata
    if len(name) > 120 or any(unicodedata.category(c).startswith("C") or c in "\u2028\u2029" for c in name):
        return None
    runtime = tuple(element.GetRuntimeId())
    if not kind or not runtime or not name:
        return None
    return (runtime, kind, name)


def review_controls(hwnd: int) -> list[dict]:
    def review(uia, automation, root, cancelled):
        controls = []
        for element in _elements(uia, automation, root):
            identity = _identity(element, uia)
            if identity:
                controls.append({"identity": identity, "type": identity[1], "name": identity[2]})
        # Identical labels cannot be distinguished in the review UI.
        counts = {}
        for item in controls:
            key = (item["type"], item["name"])
            counts[key] = counts.get(key, 0) + 1
        return [item for item in controls if counts[(item["type"], item["name"])] == 1][:MAX_CONTROLS]
    return _run_uia(hwnd, review, threading.Event())


def perform_control(hwnd: int, identity: tuple, text: str | None,
                    validate_window, cancelled: threading.Event) -> str:
    """Invoke one reviewed button or set one focused, empty, non-password field."""
    input_stamp = _last_input_tick()
    def ready():
        return (not cancelled.is_set() and _last_input_tick() == input_stamp
                and _foreground_window() == hwnd and not escape_pressed())
    def perform(uia, automation, root, stop):
        matches = []
        for element in _elements(uia, automation, root):
            current = _identity(element, uia)
            if current and current[1:] == identity[1:]:
                matches.append((element, current))
        if len(matches) != 1 or matches[0][1] != identity:
            raise ValueError("Control changed.")
        element = matches[0][0]
        pattern_id, interface = ((uia.UIA_InvokePatternId, uia.IUIAutomationInvokePattern)
                                if identity[1] == "click" else
                                (uia.UIA_ValuePatternId, uia.IUIAutomationValuePattern))
        pattern = element.GetCurrentPattern(pattern_id).QueryInterface(interface)
        if identity[1] == "insert":
            if text is None or pattern.CurrentIsReadOnly or pattern.CurrentValue != "":
                raise ValueError("Only an empty editable field can receive text.")
            focused = automation.GetFocusedElement()
            if not automation.CompareElements(element, focused):
                raise ValueError("The selected field is no longer focused.")
        if stop.is_set() or not validate_window() or _foreground_window() != hwnd:
            raise ValueError("Window changed or action cancelled.")
        if _identity(element, uia) != identity:
            raise ValueError("Control changed.")
        if identity[1] == "insert":
            focused = automation.GetFocusedElement()
            if (not automation.CompareElements(element, focused) or pattern.CurrentIsReadOnly
                    or pattern.CurrentValue != "" or stop.is_set()):
                raise ValueError("The selected field changed.")
            if not ready():
                raise ValueError("Window changed or action cancelled.")
            try:
                pattern.SetValue(text)
            except Exception as exc:
                raise ActionUncertain("Text insertion may have occurred.") from exc
            return "Text inserted into the selected field."
        if not ready():
            raise ValueError("Action cancelled.")
        try:
            pattern.Invoke()
        except Exception as exc:
            raise ActionUncertain("Button invocation may have occurred.") from exc
        return "The selected button was invoked."
    return _run_uia(hwnd, perform, cancelled, guard_input=True)


def _foreground_window() -> int:
    import ctypes
    user32 = ctypes.windll.user32
    user32.GetForegroundWindow.restype = ctypes.c_void_p
    return int(user32.GetForegroundWindow() or 0)


def escape_pressed() -> bool:
    import ctypes
    return bool(ctypes.windll.user32.GetAsyncKeyState(0x1B) & 0x8000)


def switch_keys_down() -> bool:
    import ctypes
    key_state = ctypes.windll.user32.GetAsyncKeyState
    return any(key_state(key) & 0x8000 for key in (0x12, 0x09))


def _last_input_tick() -> int:
    import ctypes
    from ctypes import wintypes
    class LastInputInfo(ctypes.Structure):
        _fields_ = [("cbSize", wintypes.UINT), ("dwTime", wintypes.DWORD)]
    info = LastInputInfo(ctypes.sizeof(LastInputInfo), 0)
    if not ctypes.windll.user32.GetLastInputInfo(ctypes.byref(info)):
        raise RuntimeError("Could not check user intervention.")
    return int(info.dwTime)


class SwitchGuard:
    """Allow only Alt+Tab while an action is armed. Never record input."""
    def __init__(self, cancelled):
        self.cancelled = cancelled
        self.switched = threading.Event()
        self.ready = threading.Event()
        self.thread_id = 0
        self.thread = None
        self.error = False

    def __enter__(self):
        self.thread = threading.Thread(target=self._listen, daemon=True, name="helpie-switch-guard")
        self.thread.start()
        if not self.ready.wait(2) or self.error:
            self.cancelled.set()
            self.__exit__(None, None, None)
            raise RuntimeError("Could not monitor cancellation.")
        return self

    def __exit__(self, *_args):
        if self.thread_id:
            import ctypes
            ctypes.windll.user32.PostThreadMessageW(self.thread_id, 0x0012, 0, 0)

    def _listen(self):
        import ctypes
        from ctypes import wintypes
        user = ctypes.windll.user32
        kernel = ctypes.windll.kernel32
        callback_type = ctypes.WINFUNCTYPE(ctypes.c_ssize_t, ctypes.c_int, wintypes.WPARAM, wintypes.LPARAM)
        user.SetWindowsHookExW.argtypes = [ctypes.c_int, callback_type, wintypes.HINSTANCE, wintypes.DWORD]
        user.SetWindowsHookExW.restype = wintypes.HANDLE
        user.CallNextHookEx.argtypes = [wintypes.HANDLE, ctypes.c_int, wintypes.WPARAM, wintypes.LPARAM]
        user.CallNextHookEx.restype = ctypes.c_ssize_t
        user.UnhookWindowsHookEx.argtypes = [wintypes.HANDLE]
        alt_down = False

        @callback_type
        def keyboard(code, message, data):
            nonlocal alt_down
            if code >= 0:
                try:
                    vk = ctypes.cast(data, ctypes.POINTER(wintypes.DWORD)).contents.value
                    down = message in (0x0100, 0x0104)
                    if vk in (0x12, 0xA4, 0xA5):
                        alt_down = down
                    elif vk == 0x09 and alt_down:
                        if down:
                            self.switched.set()
                    else:
                        self.cancelled.set()
                except Exception:
                    self.cancelled.set()
            return user.CallNextHookEx(None, code, message, data)

        @callback_type
        def mouse(code, message, data):
            # Pointer input can activate or change the target before invocation.
            if code >= 0 and message in (0x0200, 0x0201, 0x0202, 0x0204, 0x0205, 0x0207, 0x0208,
                                         0x020A, 0x020B, 0x020C, 0x020E):
                self.cancelled.set()
            return user.CallNextHookEx(None, code, message, data)

        hooks = []
        try:
            self.thread_id = kernel.GetCurrentThreadId()
            for kind, callback in ((13, keyboard), (14, mouse)):
                hook = user.SetWindowsHookExW(kind, callback, None, 0)
                if not hook:
                    raise OSError("Could not install cancellation guard.")
                hooks.append(hook)
            self.ready.set()
            message = wintypes.MSG()
            while user.GetMessageW(ctypes.byref(message), None, 0, 0) > 0:
                user.TranslateMessage(ctypes.byref(message))
                user.DispatchMessageW(ctypes.byref(message))
        except Exception:
            self.error = True
            self.cancelled.set()
        finally:
            self.cancelled.set()
            for hook in hooks:
                user.UnhookWindowsHookEx(hook)
            self.ready.set()

ACTION_TTL = 60.0
ARM_SECONDS = 10.0


class DesktopActions:
    """One-use, local UI approvals. Stop invalidates reviews and armed actions."""
    def __init__(self, windows, audit):
        self.windows = windows
        self.audit = audit
        self._lock = threading.Lock()
        self._controls = {}
        self._drafts = {}
        self._stop = threading.Event()
        self._status = {"state": "idle", "message": "No desktop action is armed."}
        self._generation = 0
        self._active = False

    def review(self, window_token):
        with self._lock:
            self._generation += 1
            generation = self._generation
            self._controls.clear()
            self._drafts.clear()
        hwnd = self.windows.resolve(window_token)
        self.windows.title(window_token)
        controls = review_controls(hwnd)
        if self.windows.resolve(window_token) != hwnd:
            raise ValueError("Window changed.")
        with self._lock:
            if generation != self._generation:
                raise ValueError("Review cancelled.")
            result = []
            for item in controls:
                token = secrets.token_hex(24)
                self._controls[token] = (window_token, hwnd, item["identity"], time.monotonic() + ACTION_TTL)
                result.append({"token": token, "type": item["type"], "name": item["name"]})
            return result

    def prepare(self, control_token, text):
        with self._lock:
            item = self._controls.get(control_token) if isinstance(control_token, str) else None
        if not item or time.monotonic() >= item[3]:
            raise ValueError("Control review expired.")
        window_token, hwnd, identity, expiry = item
        if self.windows.resolve(window_token) != hwnd:
            raise ValueError("Window changed.")
        if identity[1] == "insert":
            import action_policy
            if not action_policy.valid_desktop_text(text):
                raise ValueError("Enter up to 500 printable characters.")
        elif text not in (None, ""):
            raise ValueError("A click cannot include text.")
        token = secrets.token_hex(24)
        with self._lock:
            if self._controls.get(control_token) is not item:
                raise ValueError("Control review cancelled.")
            self._drafts.clear()
            self._drafts[token] = (item, text, expiry)
        verb = "Insert text into empty field" if identity[1] == "insert" else "Invoke button"
        preview = f"{verb}: {identity[2]}\nWindow: {self.windows.title(window_token)}"
        if identity[1] == "insert":
            preview += f"\nText: {text}"
        return token, preview

    def confirm(self, token):
        with self._lock:
            draft = self._drafts.pop(token, None) if isinstance(token, str) else None
            if not draft or time.monotonic() >= draft[2] or self._active:
                raise ValueError("Approval invalid, expired or already used.")
            item, text, expiry = draft
            self._controls.clear()
            self._stop = threading.Event()
            stop = self._stop
            self._active = True
            self._status = {"state": "armed", "message": "Use Alt+Tab to switch to the reviewed window within 10 seconds. Other input cancels."}
        self.audit("Armed reviewed desktop action", source="action")
        def run():
            window_token, hwnd, identity, _ = item
            try:
                with SwitchGuard(stop) as guard:
                    deadline = min(expiry, time.monotonic() + ARM_SECONDS)
                    while not stop.is_set() and time.monotonic() < deadline:
                        if escape_pressed():
                            raise ValueError("Action cancelled.")
                        if self.windows.resolve(window_token) != hwnd:
                            raise ValueError("Window changed.")
                        if _foreground_window() == hwnd:
                            if not guard.switched.is_set():
                                raise ValueError("Target was activated without Alt+Tab.")
                            if switch_keys_down():
                                stop.wait(0.02)
                                continue
                            result = perform_control(hwnd, identity, text,
                                lambda: self.windows.resolve(window_token) == hwnd, stop)
                            self.audit("Completed reviewed desktop action", source="action")
                            state = {"state": "complete", "message": result}
                            break
                        stop.wait(0.02)
                    else:
                        raise ValueError("Action cancelled or expired.")
            except (TimeoutError, ActionUncertain):
                state = {"state": "unknown", "message": "Automation timed out. The action may have occurred. Check the target before retrying."}
                self.audit("Desktop action result unknown", ok=False, source="action")
            except Exception:
                state = {"state": "cancelled", "message": "Action cancelled or target changed. No further action was requested."}
                self.audit("Cancelled reviewed desktop action", ok=False, source="action")
            with self._lock:
                if self._stop is stop:
                    self._status = state
                    self._active = False
        threading.Thread(target=run, daemon=True, name="helpie-desktop-action").start()
        return self.status()

    def status(self):
        with self._lock:
            return dict(self._status)

    def has_pending(self) -> bool:
        """Report live approvals or an armed action without exposing targets."""
        with self._lock:
            now = time.monotonic()
            return self._active or any(now < draft[2] for draft in self._drafts.values())

    def cancel(self):
        with self._lock:
            self._generation += 1
            self._controls.clear()
            self._drafts.clear()
            self._stop.set()
            if self._status["state"] == "armed":
                self._status = {"state": "stopping", "message": "Stop requested. Check the target if the action was already running."}
        return self.status()
