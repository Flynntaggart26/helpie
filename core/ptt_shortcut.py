"""Track a dedicated push-to-talk chord without blocking the keyboard hook."""
from __future__ import annotations

import queue
import threading


class PushToTalkGate:
    def __init__(self):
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
                self.keys.add(key)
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
                if self.active is not None and key in {"ctrl", "alt", "space"}:
                    self.active = None
                    self.actions.put(("stop", None))
                if key == "space" and self.space_consumed:
                    self.space_consumed = False
                    return False
            return not (key == "space" and self.space_consumed)
