"""Track a dedicated push-to-talk chord without blocking the keyboard hook."""
from __future__ import annotations

import queue
import threading
import time


class DoubleControlTap:
    """Recognize two short, unmodified Control taps."""
    def __init__(self, clock=time.monotonic):
        self.clock = clock
        self.down = False
        self.started = self.last = None

    def event(self, name, kind, modified=False):
        now = self.clock()
        if name not in ("ctrl", "left ctrl", "right ctrl"):
            self.started = self.last = None
            return False
        if kind == "down":
            if not self.down:
                self.down = True
                self.started = None if modified else now
            return False
        if kind != "up":
            return False
        self.down = False
        if self.started is not None and now - self.started <= .32 and not modified:
            if self.last is not None and now - self.last <= .45:
                self.last = self.started = None
                return True
            self.last = now
        else:
            self.last = None
        self.started = None
        return False


class PushToTalkGate:
    def __init__(self, hold_h=False):
        self.hold_h = hold_h
        self.h_since = None
        self.h_consumed = False
        self.hold_started = threading.Event()
        self.lock = threading.Lock()
        self.keys = set()
        self.ready = False
        self.space_consumed = False
        self.active = None
        self.actions = queue.SimpleQueue()

    def _advance_hold(self):
        """Called with the lock held. Readiness alone never starts a short tap."""
        if self.h_since is None:
            return
        elapsed = time.monotonic() - self.h_since
        if elapsed >= 3:
            self.h_since = None
        elif elapsed >= .35 and self.ready and self.keys == {"ctrl", "h"} and self.active is None:
            self.h_since = None
            self.active = object()
            self.actions.put(("start", self.active))

    def set_ready(self, ready: bool) -> None:
        with self.lock:
            self.ready = bool(ready)
            if not self.ready and self.active is not None:
                self.active = None
                self.actions.put(("stop", None))
            self._advance_hold()

    def current(self, token):
        with self.lock:
            return self.ready and self.active is token

    def selection_held(self):
        with self.lock:
            return bool(self.ready and self.active is not None and
                        ((self.h_consumed and {"ctrl", "h"} <= self.keys)
                         or (self.space_consumed and {"ctrl", "alt", "space"} <= self.keys)))

    def event(self, name, kind):
        """Return whether the original key event should pass through."""
        # Right Alt may be AltGr, which Windows can also report as Ctrl+Alt.
        key = {"left ctrl": "ctrl", "right ctrl": "ctrl", "left alt": "alt",
               "right alt": "alt gr"}.get(name, name)
        with self.lock:
            if kind == "down":
                first = key not in self.keys
                self.keys.add(key)
                if key == "h" and self.hold_h:
                    if first and self.keys == {"ctrl", "h"} and self.active is None:
                        self.h_consumed = True
                        self.h_since = time.monotonic()
                        self.hold_started.set()
                        self.actions.put(("summon", None))
                    elif not first:
                        self._advance_hold()
                    return not self.h_consumed
                if key != "ctrl":
                    self.h_since = None
                if key == "space":
                    if self.space_consumed:
                        return False
                    if self.ready and self.keys == {"ctrl", "alt", "space"}:
                        self.space_consumed = True
                        self.active = object()
                        self.actions.put(("start", self.active))
                        return False
            elif kind == "up":
                self.keys.discard(key)
                if key in {"ctrl", "h"}:
                    self.h_since = None
                if self.active is not None and key in ({"ctrl", "h"} if self.h_consumed else {"ctrl", "alt", "space"}):
                    self.active = None
                    self.actions.put(("stop", None))
                if key == "h" and self.h_consumed:
                    self.h_consumed = False
                    return False
                if key == "space" and self.space_consumed:
                    self.space_consumed = False
                    return False
            return not (key == "space" and self.space_consumed)
