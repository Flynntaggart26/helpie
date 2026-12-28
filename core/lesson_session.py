"""Control one spoken lesson without accepting callbacks from an older playback."""
from __future__ import annotations

import threading


class StaleLesson(ValueError):
    """The command refers to an older playback generation."""


def transition(state: tuple, command: str, epoch: int) -> tuple:
    """Return (segment index, generation, mode) for a matching command."""
    index, generation, mode = state
    if epoch != generation or mode == "stop":
        return state
    if command == "stop":
        return index, generation + 1, "stop"
    if command == "pause" and mode == "play":
        return index, generation + 1, "pause"
    if command == "back":
        target = max(0, index - 1)
        if target != index or mode != "pause":
            return target, generation + 1, "pause"
    if command == "next":
        return index + 1, generation + 1, "pause"
    if command in {"play", "replay"} and (mode != "play" or command == "replay"):
        return index, generation + 1, "play"
    if command == "advance" and mode == "play":
        return index + 1, generation + 1, "play"
    return state


class LessonSession:
    """Serialize controls and playback callbacks. The player queues one segment."""

    COMMANDS = frozenset({"pause", "back", "next", "replay", "stop", "play"})

    def __init__(self, total, play, halt, update=lambda *_: None):
        if not isinstance(total, int) or total < 1:
            raise ValueError("A lesson needs at least one segment.")
        self.total = total
        self._play, self._halt, self._update = play, halt, update
        self._state = (0, 0, "pause")
        self._lock = threading.RLock()

    def snapshot(self):
        with self._lock:
            index, epoch, mode = self._state
            return {"index": index, "epoch": epoch, "mode": mode, "total": self.total}

    def _publish(self):
        self._update(*self._state)

    def _start(self):
        index, epoch, _ = self._state
        if not self._play(index, epoch):
            self._state = (index, epoch + 1, "pause")
            self._publish()

    def command(self, command, epoch):
        with self._lock:
            if command not in self.COMMANDS:
                raise ValueError("Invalid lesson command.")
            if epoch != self._state[1]:
                raise StaleLesson("Stale lesson generation.")
            old = self._state
            if command == "next" and old[0] + 1 >= self.total:
                return self.snapshot()
            new = transition(old, command, epoch)
            if new[0] >= self.total:
                new = (self.total - 1, new[1], "done")
            if new == old:
                return self.snapshot()
            self._state = new
            self._halt()
            self._publish()
            if new[2] == "play":
                self._start()
            return self.snapshot()

    def finished(self, index, epoch, success):
        with self._lock:
            if self._state != (index, epoch, "play"):
                return False
            if not success:
                self._state = (index, epoch + 1, "pause")
            elif index + 1 == self.total:
                self._state = (index, epoch + 1, "done")
            else:
                self._state = transition(self._state, "advance", epoch)
            self._publish()
            if self._state[2] == "play":
                self._start()
            return True

    def close(self):
        with self._lock:
            return self.command("stop", self._state[1])
