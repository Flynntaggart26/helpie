"""Local, content-free limits for optional next-step suggestions."""
from __future__ import annotations

import threading
import time


def eligible(enabled: bool, age: int, count: int, busy: bool) -> bool:
    """Whether a completed turn may offer one suggestion."""
    return enabled is True and age >= 300 and 0 <= count < 3 and not busy


class SuggestionWindow:
    """Reserve at most one suggestion per turn and three per app session."""

    def __init__(self):
        self._lock = threading.Lock()
        self._last_time = None
        self._last_turn = None
        self._count = 0
        self._turn = 0

    def begin(self) -> int:
        """Invalidate older offers even when a turn needs no speech playback."""
        with self._lock:
            self._turn += 1
            return self._turn

    def reserve(self, enabled: bool, turn: int, busy: bool) -> bool:
        with self._lock:
            now = time.monotonic()
            age = 300 if self._last_time is None else now - self._last_time
            if turn != self._turn or self._last_turn == turn or not eligible(enabled, age, self._count, busy):
                return False
            self._last_time, self._last_turn = now, turn
            self._count += 1
            return True

    def reserve_save(self, enabled: bool, turn: int, busy: bool) -> bool:
        """Treat an explicit save as a new interaction only for the current turn."""
        with self._lock:
            now = time.monotonic()
            age = 300 if self._last_time is None else now - self._last_time
            if turn != self._turn or not eligible(enabled, age, self._count, busy):
                return False
            self._turn += 1
            self._last_time, self._last_turn = now, self._turn
            self._count += 1
            return True
