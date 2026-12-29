"""Run an approved desktop plan one step at a time, without automatic retries."""
from __future__ import annotations

import secrets
import threading
import time

from desktop_plan import can_start, check_step

VERIFY_SECONDS = 5.0
HANDOFF_SECONDS = 12.0
POLL_SECONDS = 0.05
ESCAPE_POLL_SECONDS = 0.02


def verify_result(expected: str, observed: str | None) -> bool:
    """An unreadable or different field can never confirm the approved draft."""
    return isinstance(expected, str) and isinstance(observed, str) and expected == observed


class _DeadlineStop:
    """Keep the handoff deadline effective inside a slow automation provider."""
    def __init__(self, stop, deadline):
        self._stop = stop
        self._deadline = deadline

    def is_set(self):
        return self._stop.is_set() or time.monotonic() >= self._deadline

    def set(self):
        self._stop.set()


def decision(same: bool, stopped: bool, verified: bool) -> str:
    """A stop takes precedence over target or result verification."""
    if stopped:
        return "stop"
    return "next" if same and verified else "pause"


class DesktopTaskRunner:
    """Own one task at a time. The adapter only receives approved, immutable steps.

    Adapter methods read(step, previous), execute(step, snapshot, stop) and
    verify(step, snapshot, result) must fail closed. Only verification is polled.
    """
    def __init__(self, adapter, audit_step, escape_reader=None):
        self._adapter = adapter
        self._audit_step = audit_step
        self._escape_reader = escape_reader
        self._lock = threading.RLock()
        self._stop = threading.Event()
        self._active = False
        self._status = {"task_id": None, "state": "idle", "index": 0, "total": 0,
                        "name": "", "app": "", "message": "No desktop task is running."}

    def status(self):
        with self._lock:
            return dict(self._status)

    def prepare(self, drafts, steps, source="direct"):
        """Serialize preview replacement with approval consumption and task start."""
        with self._lock:
            if self._active:
                raise ValueError("A desktop task is already running.")
            return drafts.prepare(steps, source=source)

    def start(self, token, drafts):
        """Consume the exact preview token once. No caller-supplied steps are accepted."""
        with self._lock:
            if self._active:
                raise ValueError("A desktop task is already running.")
            plan = drafts.consume(token)
            if not can_start(len(plan.steps), True, all(
                    s.name in {"open_app", "verify_window", "draft_text"} for s in plan.steps)):
                raise ValueError("Unsupported desktop plan.")
            if (any(s.name == "draft_text" for s in plan.steps)
                    and not callable(getattr(self._adapter, "read_result", None))):
                raise ValueError("Draft result reading is unavailable.")
            task_id = secrets.token_hex(16)
            stop = threading.Event()
            self._stop = stop
            self._active = True
            self._status = {"task_id": task_id, "state": "running", "index": 0,
                            "total": len(plan.steps), "name": plan.steps[0].name,
                            "app": self._app(plan.steps[0]), "message": "Desktop task started."}
            initial = dict(self._status)
        try:
            threading.Thread(target=self._run, args=(task_id, plan, stop), daemon=True,
                             name="helpie-desktop-task").start()
        except Exception:
            self._finish(task_id, "paused", "Desktop task could not start.")
            raise
        return initial

    @staticmethod
    def _app(step):
        if step.name == "open_app":
            return step.argument("app")
        if step.name == "verify_window":
            return step.argument("name")
        return step.argument("window")

    def stop(self, task_id):
        """Only the current task can be stopped by an external request."""
        with self._lock:
            if (not isinstance(task_id, str) or task_id != self._status["task_id"]
                    or not self._active):
                raise ValueError("Desktop task is no longer active.")
            self._stop.set()
            self._status["state"] = "stopping"
            self._status["message"] = "Stop requested. Check the target if an action was already running."
            return dict(self._status)

    def cancel_all(self):
        """Internal lifecycle cancellation, including requests during shutdown."""
        with self._lock:
            if self._active:
                self._stop.set()
                self._status["state"] = "stopping"
                self._status["message"] = "Stop requested. Check the target if an action was already running."

    def _finish(self, task_id, state, message):
        with self._lock:
            if self._status["task_id"] == task_id:
                if self._stop.is_set():
                    state, message = "stopped", "Stopped. Check the target if an action was already running."
                self._status.update(state=state, message=message, focus_seconds=0)
                self._active = False

    def _current(self, task_id, stop):
        # The task ID identifies the consumed approval version. Recheck it
        # alongside the cancellation event at every dispatch boundary.
        with self._lock:
            return (self._active and self._status["task_id"] == task_id
                    and self._stop is stop and not stop.is_set())

    def _stop_for_escape(self, task_id, stop):
        """A retired monitor must never cancel a replacement task."""
        with self._lock:
            if (not self._active or self._status["task_id"] != task_id
                    or self._stop is not stop or stop.is_set()):
                return
            stop.set()
            self._status.update(state="stopping",
                                message="Stop requested. Check the target if an action was already running.")

    def _check_escape(self, task_id, stop):
        # Read only the Escape key, only while this exact task is active.
        # Serialize the read with task completion so the monitor cannot outlive it.
        with self._lock:
            if not self._current(task_id, stop):
                return True
            if self._escape_reader is None:
                return False
            try:
                pressed = self._escape_reader()
            except Exception:
                # Losing the stop control must fail closed.
                pressed = True
            if pressed:
                self._stop_for_escape(task_id, stop)
            return stop.is_set()

    def _watch_escape(self, task_id, stop, done):
        while not done.wait(ESCAPE_POLL_SECONDS):
            if self._check_escape(task_id, stop):
                return

    def _run(self, task_id, plan, stop):
        previous = None
        done = threading.Event()
        index = 0
        try:
            if self._escape_reader is not None:
                threading.Thread(target=self._watch_escape, args=(task_id, stop, done),
                                 daemon=True, name="helpie-desktop-escape").start()
            for index, step in enumerate(plan.steps):
                if self._check_escape(task_id, stop):
                    break
                with self._lock:
                    if stop.is_set():
                        break
                    self._status.update(index=index, name=step.name, app=self._app(step),
                                        message="Checking target.")
                self._audit_step(task_id, index, "started")
                handoff_deadline = None
                if step.name == "draft_text" and hasattr(self._adapter, "draft_ready"):
                    handoff_deadline = time.monotonic() + HANDOFF_SECONDS
                    while not self._check_escape(task_id, stop):
                        ready = self._adapter.draft_ready(step, previous)
                        remaining = handoff_deadline - time.monotonic()
                        if remaining <= 0:
                            self._audit_step(task_id, index, "paused")
                            self._finish(task_id, "paused", "Focus timed out. No draft was inserted.")
                            return
                        if ready:
                            with self._lock:
                                self._status.update(message="Checking the empty editor.", focus_seconds=0)
                            break
                        with self._lock:
                            seconds = min(int(HANDOFF_SECONDS), int(remaining)+1)
                            self._status.update(focus_seconds=seconds,
                                                message=f"Focus the approved editor to insert text ({seconds}s).")
                        stop.wait(min(POLL_SECONDS, remaining))
                    if stop.is_set():
                        self._audit_step(task_id, index, "stopped")
                        break
                # Read twice immediately before dispatch to detect changed targets.
                snapshot = self._adapter.read(step, previous)
                current = self._adapter.read(step, previous)
                stopped = self._check_escape(task_id, stop)
                same = check_step((snapshot,), (current,), stopped) == "next"
                outcome = decision(same, stopped, snapshot is not None and current is not None)
                if outcome != "next":
                    self._audit_step(task_id, index, "stopped" if outcome == "stop" else "paused")
                    self._finish(task_id, "paused", "Target changed. Review the task before trying again.")
                    return
                if handoff_deadline is not None and time.monotonic() >= handoff_deadline:
                    self._audit_step(task_id, index, "paused")
                    self._finish(task_id, "paused", "Focus timed out. No draft was inserted.")
                    return
                if self._check_escape(task_id, stop):
                    self._audit_step(task_id, index, "stopped")
                    break
                if (step.name == "draft_text"
                        and not callable(getattr(self._adapter, "read_result", None))):
                    raise ValueError("Draft result reading is unavailable.")
                action_stop = _DeadlineStop(stop, handoff_deadline) if handoff_deadline is not None else stop
                result = self._adapter.execute(step, current, action_stop)
                deadline = time.monotonic() + VERIFY_SECONDS
                with self._lock:
                    if not stop.is_set():
                        self._status.update(message="Verifying the result.")
                verified = False
                while not self._check_escape(task_id, stop) and time.monotonic() < deadline:
                    if step.name == "draft_text":
                        observed = self._adapter.read_result(step, current, deadline, stop)
                        matched = verify_result(step.argument("text"), observed)
                    else:
                        matched = self._adapter.verify(step, current, result, deadline, stop)
                    if matched:
                        verified = time.monotonic() <= deadline
                        break
                    stop.wait(min(POLL_SECONDS, max(0, deadline - time.monotonic())))
                outcome = decision(True, stop.is_set(), verified)
                self._audit_step(task_id, index, {"next": "complete", "stop": "stopped",
                                                  "pause": "paused"}[outcome])
                if outcome != "next":
                    self._finish(task_id, "paused", "Result unverified. Check the target before trying again.")
                    return
                previous = (step, current, result)
            self._finish(task_id, "stopped" if stop.is_set() else "complete",
                         "Desktop task stopped." if stop.is_set() else "Desktop task completed.")
        except Exception:
            # A provider can fail after acting. Never dispatch the step again.
            self._audit_step(task_id, index, "paused")
            self._finish(task_id, "paused", "Action could not be verified. Check the target before trying again.")
        finally:
            done.set()
