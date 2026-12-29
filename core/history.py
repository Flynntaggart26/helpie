"""Chat history saved to data/history.json.

A chat is {id, title, created, updated, messages:[{role, text, time}]}.
The newest chat is what the UI restores on launch.
"""
from __future__ import annotations

import datetime as dt
import copy
import json
import threading
import uuid
from collections import deque
from typing import Optional

import config
import recall_links

PATH = config.DATA_DIR / "history.json"
MAX_CHATS = 60
MAX_MESSAGES = 400


def resolve_card(thread: str, card_id: str, revision: int) -> dict | None:
    """Resolve only the live, unmodified snapshot belonging to this conversation."""
    import visual_notes

    if not isinstance(thread, str) or not thread or type(revision) is not int or revision < 1:
        return None
    card = visual_notes.get_card(card_id)
    if not card or card.get("retired") or card.get("thread") != thread or card.get("revision") != revision:
        return None
    return dict(card)


def _now() -> str:
    return dt.datetime.now().strftime("%Y-%m-%d %H:%M")


def _valid_history(raw) -> bool:
    return isinstance(raw, list) and all(
        isinstance(chat, dict) and isinstance(chat.get("messages"), list)
        and all(field not in chat or isinstance(chat[field], str)
                for field in ("id", "title", "created", "updated"))
        and all(isinstance(message, dict) and isinstance(message.get("text"), str)
                and bool(message["text"])
                and ("role" not in message or isinstance(message["role"], str))
                and ("time" not in message or isinstance(message["time"], str))
                for message in chat["messages"])
        for chat in raw
    )


class History:
    def __init__(self, recall_enabled: bool = False) -> None:
        self._lock = threading.RLock()
        self.recall_enabled = recall_enabled is True
        self._discarded_links = False
        self.chats: list[dict] = self._load()
        self.current: Optional[str] = self.chats[0]["id"] if self.chats else None
        if self._discarded_links:
            self._save()

    # -- storage -------------------------------------------------------- #
    def _load(self) -> list[dict]:
        try:
            raw = json.loads(PATH.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return []
        if not _valid_history(raw):
            return []
        chats = []
        for chat in raw if isinstance(raw, list) else []:
            if not isinstance(chat, dict):
                continue
            messages = [
                {"role": str(m.get("role", "assistant")), "text": str(m.get("text", "")),
                 "time": str(m.get("time", "")),
                 **({"lesson": lesson} if (lesson := self._clean_lesson(m.get("lesson"))) else {})}
                for m in chat.get("messages", []) if isinstance(m, dict) and m.get("text")
            ]
            note = chat.get("recall_note")
            valid_note = isinstance(note, str) and 0 < len(note) <= 80
            if note is not None and (not self.recall_enabled or not valid_note):
                self._discarded_links = True
            if not messages and not (self.recall_enabled and valid_note):
                continue
            entry = {
                "id": str(chat.get("id") or uuid.uuid4().hex[:10]),
                "title": str(chat.get("title") or "Chat"),
                "created": str(chat.get("created") or _now()),
                "updated": str(chat.get("updated") or _now()),
                "messages": messages,
            }
            if self.recall_enabled and valid_note:
                entry["recall_note"] = note
            chats.append(entry)
        return chats[:MAX_CHATS]

    def set_recall_enabled(self, enabled: bool) -> None:
        with self._lock:
            if enabled is not True or not self.recall_enabled:
                for chat in self.chats:
                    chat.pop("recall_note", None)
                self.recall_enabled = False
                self._save(strict=True)
            self.recall_enabled = enabled is True

    def remember_note(self, thread: str, note_id: str) -> bool:
        with self._lock:
            if not self.recall_enabled or not isinstance(note_id, str) or not 0 < len(note_id) <= 80:
                return False
            chat = next((item for item in self.chats if item["id"] == thread), None)
            if chat is None:
                return False
            previous = chat.get("recall_note")
            chat["recall_note"] = note_id
            try:
                self._save(strict=True)
            except OSError:
                if previous is None:
                    chat.pop("recall_note", None)
                else:
                    chat["recall_note"] = previous
                raise
            return True

    def recalled_note(self, thread: str, saved: set) -> str | None:
        with self._lock:
            if not self.recall_enabled:
                return None
            chat = next((item for item in self.chats if item["id"] == thread), None)
            links = {thread: chat.get("recall_note")} if chat else {}
            return recall_links.resolve(links, thread, saved)

    def forget_note(self, note_id: str) -> None:
        with self._lock:
            changed = False
            for chat in self.chats:
                if chat.get("recall_note") == note_id:
                    del chat["recall_note"]
                    changed = True
            if changed:
                self._save(strict=True)

    def forget_thread_note(self, thread: str) -> bool:
        with self._lock:
            chat = next((item for item in self.chats if item["id"] == thread), None)
            if not chat or "recall_note" not in chat:
                return False
            previous = chat["recall_note"]
            del chat["recall_note"]
            try:
                self._save(strict=True)
            except OSError:
                chat["recall_note"] = previous
                raise
            return True

    def _save(self, *, strict: bool = False) -> None:
        try:
            with config._WRITE_LOCK:
                raw = config._validate_json_file(PATH, list)
                if raw is not None and not _valid_history(raw):
                    raise OSError("Existing history has an unexpected format; it was not overwritten.")
                config.atomic_json(PATH, self.chats)
        except OSError:
            if strict:
                raise

    # -- api ------------------------------------------------------------ #
    def new_chat(self) -> dict:
        with self._lock:
            chat = {
                "id": uuid.uuid4().hex[:10],
                "title": "New chat",
                "created": _now(),
                "updated": _now(),
                "messages": [],
            }
            self.chats.insert(0, chat)
            self.chats = self.chats[:MAX_CHATS]
            self.current = chat["id"]
            self._save()
            return copy.deepcopy(chat)

    def current_chat(self) -> dict:
        with self._lock:
            if not self.current:
                return self.new_chat_locked()
            for chat in self.chats:
                if chat["id"] == self.current:
                    return chat
            return self.new_chat_locked()

    def new_chat_locked(self) -> dict:
        chat = {
            "id": uuid.uuid4().hex[:10],
            "title": "New chat",
            "created": _now(),
            "updated": _now(),
            "messages": [],
        }
        self.chats.insert(0, chat)
        self.current = chat["id"]
        self._save()
        return chat

    @staticmethod
    def _clean_lesson(value) -> dict | None:
        if not isinstance(value, dict):
            return None
        ident, title = value.get("id"), value.get("title")
        if not isinstance(ident, str) or not ident or len(ident) > 80:
            return None
        if not isinstance(title, str) or not title.strip():
            return None
        return {"id": ident, "title": " ".join(title.split())[:80]}

    def lesson_rows(self, thread: str) -> list[dict]:
        """Derive recall rows from this chat's existing messages only."""
        with self._lock:
            chat = next((item for item in self.chats if item["id"] == thread), None)
            if not chat:
                return []
            rows = deque(maxlen=6)
            for message in chat["messages"]:
                lesson = self._clean_lesson(message.get("lesson"))
                if message.get("role") == "assistant" and lesson:
                    rows.append({"thread": thread, **lesson, "text": message["text"][:2000]})
            return list(rows)

    def append(self, role: str, text: str, *, lesson=None, thread=None) -> None:
        text = (text or "").strip()
        if not text:
            return
        with self._lock:
            if thread is None:
                chat = self.current_chat()
            else:
                chat = next((item for item in self.chats if item["id"] == thread), None)
                if chat is None:
                    return
            message = {"role": role, "text": text, "time": _now()}
            clean_lesson = self._clean_lesson(lesson) if role == "assistant" else None
            if clean_lesson:
                message["lesson"] = clean_lesson
            chat["messages"].append(message)
            chat["messages"] = chat["messages"][-MAX_MESSAGES:]
            chat["updated"] = _now()
            if chat["title"] in ("", "New chat") and role == "user":
                title = " ".join(text.split())
                chat["title"] = (title[:38] + "…") if len(title) > 38 else title
            self.chats.sort(key=lambda item: item.get("updated", ""), reverse=True)
            self._save()

    def list_chats(self) -> list[dict]:
        with self._lock:
            return [
                {"id": chat["id"], "title": chat["title"], "updated": chat["updated"],
                 "created": chat["created"], "count": len(chat["messages"]),
                 "current": chat["id"] == self.current}
                for chat in sorted(self.chats, key=lambda item: item.get("updated", ""), reverse=True)
            ]

    def get(self, chat_id: str) -> Optional[dict]:
        with self._lock:
            for chat in self.chats:
                if chat["id"] == chat_id:
                    return copy.deepcopy(chat)
        return None

    def select(self, chat_id: str) -> Optional[dict]:
        with self._lock:
            for chat in self.chats:
                if chat["id"] == chat_id:
                    self.current = chat_id
                    return copy.deepcopy(chat)
        return None

    def delete(self, chat_id: str) -> bool:
        with self._lock:
            before = len(self.chats)
            self.chats = [chat for chat in self.chats if chat["id"] != chat_id]
            if len(self.chats) == before:
                return False
            if self.current == chat_id:
                if not self.chats:
                    self.new_chat_locked()
                    return True
                self.current = self.chats[0]["id"]
            self._save()
            return True
