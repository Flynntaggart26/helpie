"""Bounded, conversation-scoped access to textual lesson history."""
from __future__ import annotations

from collections import OrderedDict
import re

MAX_LESSONS = 6
MAX_CONTEXT = 2000


def _latest(rows, thread):
    if not isinstance(thread, str) or not thread:
        return {}
    latest = OrderedDict()
    for row in rows:
        if not isinstance(row, dict) or row.get("thread") != thread:
            continue
        ident = row.get("id")
        if not isinstance(ident, str) or not ident:
            continue
        latest.pop(ident, None)
        if row.get("deleted"):
            continue
        latest[ident] = row
        if len(latest) > MAX_LESSONS:
            latest.popitem(last=False)
    return latest


def recent(rows, thread: str) -> list[str]:
    """Return up to six distinct active lesson IDs, newest first."""
    return list(reversed(_latest(rows, thread)))


def context(rows, thread: str) -> list[dict]:
    """Select only bounded textual data from this conversation."""
    by_id = _latest(rows, thread)
    ids = list(reversed(by_id))
    remaining = MAX_CONTEXT
    per_lesson = MAX_CONTEXT // max(1, len(ids))
    result = []
    for ident in ids:
        row = by_id[ident]
        text = row.get("text", "")
        if not isinstance(text, str) or not text or not remaining:
            continue
        title = row.get("title", "")
        title = title[:80] if isinstance(title, str) else ""
        title = title[:min(per_lesson, remaining)]
        text = text[:max(0, min(per_lesson - len(title), remaining - len(title)))]
        remaining -= len(title) + len(text)
        if text:
            result.append({"id": ident, "title": title, "text": text})
    return result


def is_followup(text: str) -> bool:
    """Recognize requests to revisit a lesson without matching ordinary questions."""
    return bool(re.fullmatch(
        r"\s*(?:(?:please\s+)?(?:explain|repeat|revisit|show)\s+"
        r"(?:it|that|this|(?:the\s+)?(?:last|previous|earlier)\s+(?:lesson|explanation|answer)|"
        r"(?:the\s+)?lesson)\s*(?:again|please|once more)?|"
        r"(?:please\s+)?(?:explain|repeat|show)\s+.{1,80}?\s+(?:again|once more)|"
        r"(?:bunu|onu|son (?:dersi|açıklamayı)|önceki (?:dersi|açıklamayı))\s+"
        r"(?:tekrar |yeniden )?(?:açıkla|anlat|göster)(?:r mısın)?|"
        r"(?:tekrar|yeniden) açıkla(?:r mısın)?)\s*[.!?]*\s*", text, re.I))


def select(data: list[dict], text: str) -> list[dict]:
    """Narrow by an explicitly named title, preserving ambiguity otherwise."""
    named = [row for row in data if row.get("title") and
             row["title"].casefold() in text.casefold()]
    return named if named else data
