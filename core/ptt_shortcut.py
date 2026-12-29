"""Track a dedicated push-to-talk chord without blocking the keyboard hook."""
from __future__ import annotations

import queue
import threading
import time


class PushToTalkGate:
    def __init__(self, hold_h=False):
        self.hold_h = hold_h
        self.h_since = None
        self.h_consumed = False
        self.lock = threading.Lock()
        self.keys = set()
        self.ready = False
        self.space_consumed = False
        self.active = None
        self.actions = queue.SimpleQueue()

    def set_ready(self, ready):
        with self.lock:
            self.ready = bool(ready)
            if not self.ready and self.active is not None:
                self.active = None
                self.actions.put(("stop", None))
            if self.h_since is not None and self.ready:
                elapsed = time.monotonic() - self.h_since
                if elapsed >= .35:
                    self.h_since = None
                    if elapsed < 3 and self.keys == {"ctrl", "h"} and self.active is None:
                        self.active = object()
                        self.actions.put(("start", self.active))

    def current(self, token):
        with self.lock:
            return self.ready and self.active is token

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
                        self.actions.put(("summon", None))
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
