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
        if not isinstance(ident, str) or not 0 < len(ident) <= 80:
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
    ids = list(reversed(by_id))[:3]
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
        text = text[:max(0, min(per_lesson - len(ident) - len(title),
                               remaining - len(ident) - len(title)))]
        remaining -= len(ident) + len(title) + len(text)
        if text:
            result.append({"id": ident, "title": title, "text": text})
    return result


_ORDINALS = {
    "first": 1, "second": 2, "third": 3, "fourth": 4, "fifth": 5, "sixth": 6,
    "birinci": 1, "ilk": 1, "ikinci": 2, "üçüncü": 3, "dördüncü": 4,
    "beşinci": 5, "altıncı": 6,
}
_STEP_REQUEST = re.compile(
    r"\s*(?:(?:please\s+)?(?:explain|repeat|show)\s+(?:the\s+)?"
    r"(?P<en>first|second|third|fourth|fifth|sixth|[1-6])\s+step|"
    r"(?P<tr>birinci|ilk|ikinci|üçüncü|dördüncü|beşinci|altıncı|[1-6]\.?)"
    r"\s+ad[ıi]m[ıi]\s+(?:açıkla|anlat|göster)(?:r mısın|abilir misin)?)"
    r"\s*[.!?]*\s*", re.I)


def _step_number(text: str) -> int | None:
    match = _STEP_REQUEST.fullmatch(text)
    if not match:
        return None
    word = (match.group("en") or match.group("tr")).replace("İ", "i").casefold().rstrip(".")
    return _ORDINALS.get(word) or (int(word) if word.isdigit() else None)


def is_followup(text: str) -> bool:
    """Recognize requests to revisit a lesson without matching ordinary questions."""
    return _step_number(text) is not None or bool(re.fullmatch(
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
    selected = named if named else data
    number = _step_number(text)
    if number is None:
        result = []
        for row in selected[:3]:
            lines = row["text"].splitlines()
            step_indices = [i for i, line in enumerate(lines) if _is_step(line)]
            if len(step_indices) > 3:
                omitted = set(step_indices[:-3])
                lines = [line for i, line in enumerate(lines) if i not in omitted]
            result.append({**row, "text": "\n".join(lines)})
        return result
    if not selected:
        return []
    # Context is newest first. A bare step request refers to the latest lesson.
    row = selected[0]
    lines = [line.strip() for line in row["text"].splitlines() if line.strip()]
    marked = {}
    for line in lines:
        match = re.match(r"(?:step|ad[ıi]m)\s*([1-9]\d*)\s*[:.)-]\s*|([1-9]\d*)[.)]\s+", line, re.I)
        if match:
            marked[int(match.group(1) or match.group(2))] = line
    if marked:
        step = marked.get(number)
    else:
        # Math lessons store one equation and its explanation on each line.
        steps = [line for line in lines if _is_step(line)]
        step = steps[number - 1] if number <= len(steps) else None
    return [{**row, "text": step}] if step else []


def _is_step(line: str) -> bool:
    line = line.strip()
    return bool(re.match(r"(?:step|ad[ıi]m)\s*[1-9]\d*\s*[:.)-]|[1-9]\d*[.)]\s+", line, re.I)
                or (" — " in line and not line.startswith(("Answer:", "Check:", "Area ="))))


def followup(rows: list[dict], thread: str, text: str) -> list[dict]:
    """Return bounded, current-chat lesson text for a recognized follow-up."""
    if not is_followup(text):
        return []
    return select(context(rows, thread), text)[:3]
