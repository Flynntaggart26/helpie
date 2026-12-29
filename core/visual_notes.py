"""Local, bounded storage for editable strokes and validated vector answers."""
from __future__ import annotations

import datetime as dt
import json
import math
import re
import threading
import time
import uuid

import config
import math_teaching
from note_scene import validate_diagram, validate_scene

NOTES_FILE = config.DATA_DIR / "visual_notes.json"
MAX_NOTES = 100
MAX_STROKES = 200
MAX_POINTS_PER_STROKE = 500
MAX_POINTS_TOTAL = 10_000
MAX_TITLE_LENGTH = 120
MAX_BODY_LENGTH = 8000
MAX_STORE_BYTES = 5_000_000
MAX_VISUAL_ITEMS = 3
ALLOWED_COLORS = {"#55d6ff", "#f59e0b", "#f472b6", "#f8fafc"}
_ID_RE = re.compile(r"^[0-9a-f]{32}$")
_lock = threading.RLock()
_cards: dict[str, tuple[float, dict]] = {}
_card_lock = threading.Lock()
MAX_CARDS = 32
CARD_LIFETIME = 3600


def _read_unlocked() -> list[dict]:
    try:
        if NOTES_FILE.stat().st_size > MAX_STORE_BYTES:
            raise ValueError("Visual note storage is too large.")
    except FileNotFoundError:
        return []
    try:
        raw = NOTES_FILE.read_text(encoding="utf-8")
    except FileNotFoundError:
        return []
    payload = json.loads(raw)
    if not isinstance(payload, list):
        raise ValueError("Visual note storage is invalid.")
    notes = []
    seen_ids: set[str] = set()
    for item in payload:
        if (not isinstance(item, dict)
                or not {"id", "title", "updated_at", "strokes"} <= set(item)
                or not set(item) <= {"id", "title", "updated_at", "strokes", "visual_items", "body"}
                or not isinstance(item.get("id"), str) or not _ID_RE.fullmatch(item["id"])
                or item["id"] in seen_ids
                or not isinstance(item.get("title"), str) or not item["title"].strip()
                or len(item["title"]) > MAX_TITLE_LENGTH
                or any(ord(char) < 32 for char in item["title"])
                or not isinstance(item.get("updated_at"), str)
                or len(item["updated_at"]) > 40):
            raise ValueError("Visual note storage contains an invalid note.")
        seen_ids.add(item["id"])
        notes.append({"id": item["id"], "title": item["title"],
                      "updated_at": item["updated_at"],
                      "strokes": _normalize_strokes(item["strokes"]),
                      "visual_items": _normalize_visual_items(item.get("visual_items", [])),
                      "body": _normalize_body(item.get("body", ""))})
    return notes


def _write_unlocked(items: list[dict]) -> None:
    NOTES_FILE.parent.mkdir(parents=True, exist_ok=True)
    temporary = NOTES_FILE.with_suffix(".json.tmp")
    encoded = json.dumps(items, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    if len(encoded) > MAX_STORE_BYTES:
        raise ValueError("Visual notes reached the local storage limit. Delete an old note first.")
    temporary.write_bytes(encoded)
    temporary.replace(NOTES_FILE)


def _normalize_body(value: object) -> str:
    if (not isinstance(value, str) or len(value) > MAX_BODY_LENGTH
            or any(ord(char) < 32 and char not in "\n\r\t" for char in value)):
        raise ValueError("Note text must be at most 8,000 characters.")
    return value.replace("\r\n", "\n").replace("\r", "\n")


def create_card(title: str, body: str, visual_items: object = None,
                strokes: object = None, note_id: str = "", thread: str | None = None,
                response_id=None, turn=None) -> dict:
    """Create a transient presentation. Only save_note writes anything to disk."""
    if (not isinstance(title, str) or not title.strip() or len(title) > MAX_TITLE_LENGTH
            or any(ord(char) < 32 for char in title)):
        raise ValueError("Enter a title up to 120 characters.")
    body = _normalize_body(body)
    items = _normalize_visual_items([] if visual_items is None else visual_items)
    marks = _normalize_strokes([] if strokes is None else strokes)
    if not body.strip() and not items and not marks:
        raise ValueError("A paper card needs text or a drawing.")
    card = {"id": uuid.uuid4().hex, "revision": 1, "title": title.strip(), "body": body,
            "visual_items": items, "strokes": marks}
    if isinstance(thread, str) and thread:
        card["thread"] = thread
    if isinstance(response_id, str) and response_id:
        card["response_id"] = response_id
        if type(turn) is int:
            card["turn"] = turn
    if note_id:
        if not isinstance(note_id, str) or not _ID_RE.fullmatch(note_id):
            raise ValueError("Invalid visual note ID.")
        card["note_id"] = note_id
    with _card_lock:
        now = time.monotonic()
        for key in list(_cards):
            if _cards[key][0] <= now:
                del _cards[key]
        while len(_cards) >= MAX_CARDS:
            del _cards[next(iter(_cards))]
        _cards[card["id"]] = (now + CARD_LIFETIME, card)
    return card


def get_card(card_id: str) -> dict | None:
    if not isinstance(card_id, str) or not _ID_RE.fullmatch(card_id):
        return None
    with _card_lock:
        entry = _cards.get(card_id)
        if not entry or entry[0] <= time.monotonic():
            _cards.pop(card_id, None)
            return None
        return entry[1]


def get_live_card(card_id: str) -> dict | None:
    """Return a usable snapshot, excluding cards retired by note changes."""
    card = get_card(card_id)
    return card if card and not card.get("retired") else None


def discard_card(card_id: str) -> None:
    with _card_lock:
        _cards.pop(card_id, None)


def invalidate_note_cards(note_id: str, response_ids=()) -> list[dict]:
    """Retire snapshots of an edited or deleted note without changing open editors."""
    if not isinstance(note_id, str) or not _ID_RE.fullmatch(note_id):
        return []
    with _card_lock:
        responses = set(response_ids)
        responses.update(card["response_id"] for _, card in _cards.values()
                         if card.get("note_id") == note_id and card.get("response_id"))
        invalidated = []
        for _, card in _cards.values():
            if (card.get("note_id") == note_id or card.get("response_id") in responses) and not card.get("retired"):
                card["retired"] = True
                invalidated.append({"card_id": card["id"], "revision": card["revision"]})
                card["revision"] += 1
        return invalidated


def bind_card_note(card_id: str, previous_id: str, note_id: str) -> None:
    with _card_lock:
        entry = _cards.get(card_id) if isinstance(card_id, str) else None
        if entry and entry[0] > time.monotonic() and (entry[1].get("note_id") or "") == previous_id:
            entry[1]["note_id"] = note_id


def _normalize_strokes(value: object) -> list[dict]:
    if not isinstance(value, list) or len(value) > MAX_STROKES:
        raise ValueError("A visual note can contain up to 200 strokes.")
    result: list[dict] = []
    point_count = 0
    for stroke in value:
        if not isinstance(stroke, dict) or set(stroke) != {"color", "size", "points"}:
            raise ValueError("A stroke has an invalid format.")
        color = stroke["color"]
        size = stroke["size"]
        points = stroke["points"]
        if not isinstance(color, str) or color not in ALLOWED_COLORS:
            raise ValueError("A stroke uses an unsupported color.")
        if isinstance(size, bool) or not isinstance(size, (int, float)) or not 1 <= size <= 20:
            raise ValueError("A stroke size is out of range.")
        if not isinstance(points, list) or not 1 <= len(points) <= MAX_POINTS_PER_STROKE:
            raise ValueError("A stroke has too many points.")
        point_count += len(points)
        if point_count > MAX_POINTS_TOTAL:
            raise ValueError("A visual note has too many points.")
        clean_points: list[dict[str, float]] = []
        for point in points:
            if not isinstance(point, dict) or set(point) != {"x", "y"}:
                raise ValueError("A point has an invalid format.")
            x, y = point["x"], point["y"]
            if any(isinstance(number, bool) or not isinstance(number, (int, float))
                   for number in (x, y)):
                raise ValueError("A point is outside the note canvas.")
            try:
                x, y = float(x), float(y)
            except OverflowError as exc:
                raise ValueError("A point is outside the note canvas.") from exc
            if any(not math.isfinite(number) or not 0 <= number <= 1 for number in (x, y)):
                raise ValueError("A point is outside the note canvas.")
            clean_points.append({"x": x, "y": y})
        result.append({"color": color, "size": float(size), "points": clean_points})
    return result


def _normalize_visual_items(value: object) -> list[dict]:
    if not isinstance(value, list) or len(value) > MAX_VISUAL_ITEMS:
        raise ValueError("A visual note can contain up to three visual items.")
    if not value:
        return []
    if any(isinstance(item, dict) and item.get("kind") in {"scene2d", "scene3d", "math_lesson"} for item in value):
        result = []
        for item in value:
            if isinstance(item, dict) and item.get("kind") == "math_lesson":
                lesson = math_teaching.validate_lesson(item)
                if lesson is None:
                    raise ValueError("Invalid math lesson.")
                result.append(lesson)
            elif isinstance(item, dict) and item.get("kind") in {"scene2d", "scene3d"}:
                if set(item) != {"kind", "scene"}:
                    raise ValueError("Invalid 3D visual item.")
                # Keep the validated scene intact so drawing steps and dashed lines
                # survive both card creation and notebook save/open.
                validator = validate_scene if item["kind"] == "scene3d" else validate_diagram
                result.append({"kind": item["kind"], "scene": validator(item["scene"])})
            else:
                result.extend(_normalize_visual_items([item]))
        return result
    raw_items = []
    for item in value:
        if not isinstance(item, dict):
            raise ValueError("A visual answer has an invalid format.")
        source = dict(item)
        if source.get("kind") == "graph":
            source.pop("segments", None)  # Recompute bounded points from its expression.
            source.pop("y_range", None)
        raw_items.append(source)
    try:
        from brain import VISUAL_RESPONSE_MARKER, VISUAL_SCHEMA_VERSION, _parse_visual_response
        payload = json.dumps({"version": VISUAL_SCHEMA_VERSION, "items": raw_items},
                             ensure_ascii=True, allow_nan=False, separators=(",", ":"))
        _, clean = _parse_visual_response(VISUAL_RESPONSE_MARKER + payload)
    except (TypeError, ValueError, OverflowError) as exc:
        raise ValueError("A visual answer could not be validated.") from exc
    if len(clean) != len(value):
        raise ValueError("A visual answer could not be validated.")
    return clean


def list_notes() -> list[dict]:
    with _lock:
        notes = _read_unlocked()
        return [{"id": note["id"], "title": note["title"], "updated_at": note["updated_at"],
                 "stroke_count": len(note["strokes"]),
                 "visual_count": len(note["visual_items"])} for note in reversed(notes)]


def get_note(note_id: str) -> dict | None:
    if not _ID_RE.fullmatch(note_id or ""):
        return None
    with _lock:
        return next((dict(note) for note in _read_unlocked() if note["id"] == note_id), None)


def save_note(note_id: str, title: str, strokes: object,
              visual_items: object = None, body: object = None) -> dict:
    if not isinstance(title, str):
        raise ValueError("Enter a title up to 120 characters.")
    title = title.strip()
    if not title or len(title) > MAX_TITLE_LENGTH or any(ord(char) < 32 for char in title):
        raise ValueError("Enter a title up to 120 characters.")
    clean_strokes = _normalize_strokes(strokes)
    now = dt.datetime.now().astimezone().isoformat(timespec="minutes")
    with _lock:
        notes = _read_unlocked()
        existing = None
        if note_id:
            if not _ID_RE.fullmatch(note_id):
                raise ValueError("The visual note ID is invalid.")
            existing = next((note for note in notes if note["id"] == note_id), None)
            if existing is None:
                raise ValueError("That visual note no longer exists.")
        elif len(notes) >= MAX_NOTES:
            raise ValueError("Helpie can keep up to 100 visual notes. Delete one to make room.")
        visual_source = (existing["visual_items"] if visual_items is None and existing
                         else [] if visual_items is None else visual_items)
        clean_visual_items = _normalize_visual_items(visual_source)
        note = {"id": existing["id"] if existing else uuid.uuid4().hex,
                "title": title, "updated_at": now, "strokes": clean_strokes,
                "visual_items": clean_visual_items,
                "body": _normalize_body(existing.get("body", "") if body is None and existing
                                        else "" if body is None else body)}
        if existing:
            notes[notes.index(existing)] = note
        else:
            notes.append(note)
        _write_unlocked(notes)
        return dict(note)


def delete_note(note_id: str) -> bool:
    if not _ID_RE.fullmatch(note_id or ""):
        raise ValueError("The visual note ID is invalid.")
    with _lock:
        notes = _read_unlocked()
        remaining = [note for note in notes if note["id"] != note_id]
        if len(remaining) == len(notes):
            return False
        _write_unlocked(remaining)
        return True
