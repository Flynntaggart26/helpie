from __future__ import annotations

import copy
import sys
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "core"))
import server


class MemoryHistory:
    def __init__(self):
        self.chats = {key: {"id": key, "messages": []} for key in ("a", "b")}
        self.current = "a"

    def new_chat(self):
        key = "new"
        self.chats[key] = {"id": key, "messages": []}
        self.current = key
        return self.get(key)

    def get(self, key):
        return copy.deepcopy(self.chats.get(key))

    def select(self, key):
        if key not in self.chats:
            return None
        self.current = key
        return self.get(key)

    def delete(self, key):
        if key not in self.chats:
            return False
        del self.chats[key]
        if self.current == key:
            self.current = next(iter(self.chats))
        return True

    def list_chats(self):
        return list(self.chats)


class ObservedLock:
    def __init__(self, scheduled):
        self.lock = threading.Lock()
        self.scheduled = scheduled

    def __enter__(self):
        if threading.current_thread().name == "second":
            self.scheduled.set()
        self.lock.acquire()
        return self

    def __exit__(self, *args):
        self.lock.release()


class ChatSelectionInterleavingTests(unittest.TestCase):
    def run_interleaving(self, first, second):
        scheduled = threading.Event()
        app = SimpleNamespace(history=MemoryHistory(), bus=server.EventBus(),
                              brain=Mock(), cancel_turns=Mock(),
                              _chat_selection_lock=ObservedLock(scheduled))
        reached = threading.Event()
        release = threading.Event()
        push = app.bus.push

        def delayed_push(event):
            if event["type"] == "chat_selected" and threading.current_thread().name == "first":
                reached.set()
                if not release.wait(3):
                    raise AssertionError("publication was not released")
            return push(event)

        app.bus.push = delayed_push
        responses = {}
        errors = []

        def request(name, path, body):
            try:
                handler = server.Handler.__new__(server.Handler)
                handler.app = app
                handler.path = path
                handler._body = Mock(return_value=body)
                handler._trusted_local_request = Mock(return_value=True)
                handler._authorized_api = Mock(return_value=True)
                handler._json = lambda data, *args: responses.__setitem__(name, data)
                handler.do_POST()
            except BaseException as exc:
                errors.append(exc)
            finally:
                if name == "second":
                    scheduled.set()

        one = threading.Thread(target=request, args=("first", *first), name="first")
        two = threading.Thread(target=request, args=("second", *second), name="second")
        one.start()
        try:
            self.assertTrue(reached.wait(3), "first request did not reach publication")
            two.start()
            self.assertTrue(scheduled.wait(3), "second request did not run")
        finally:
            release.set()
            one.join(3)
            if two.ident is not None:
                two.join(3)
        self.assertFalse(one.is_alive() or two.is_alive())
        self.assertEqual(errors, [])
        selected = [event for event in app.bus.since(0) if event["type"] == "chat_selected"]
        self.assertEqual(len(selected), 2)
        latest = selected[-1]
        self.assertEqual(latest["chat"]["id"], app.history.current)
        for name in ("first", "second"):
            response = responses[name]
            self.assertTrue(response["ok"])
            if "chat" in response:
                event = next(item for item in selected if item["id"] == response["event_after"])
                self.assertEqual(event["chat"], response["chat"])
                if name == "second":
                    self.assertEqual(event, latest)
        self.assertLess(selected[0]["id"], latest["id"])

    def test_new_then_select(self):
        self.run_interleaving(("/api/new_chat", {}), ("/api/history/select", {"id": "b"}))

    def test_select_then_new(self):
        self.run_interleaving(("/api/history/select", {"id": "b"}), ("/api/new_chat", {}))

    def test_delete_then_select(self):
        self.run_interleaving(("/api/history/delete", {"id": "a"}), ("/api/history/select", {"id": "b"}))

    def test_select_then_delete_current(self):
        self.run_interleaving(("/api/history/select", {"id": "b"}), ("/api/history/delete", {"id": "b"}))

    def test_missing_selection_remains_404(self):
        app = SimpleNamespace(history=MemoryHistory(), bus=server.EventBus(),
                              _chat_selection_lock=threading.Lock())
        handler = server.Handler.__new__(server.Handler)
        handler.app = app
        handler.path = "/api/history/select"
        handler._body = Mock(return_value={"id": "missing"})
        handler._trusted_local_request = Mock(return_value=True)
        handler._authorized_api = Mock(return_value=True)
        handler._json = Mock()
        handler.do_POST()
        handler._json.assert_called_once_with({"error": "chat not found"}, 404)
        self.assertEqual(app.history.current, "a")
        self.assertEqual(app.bus.since(0), [])
