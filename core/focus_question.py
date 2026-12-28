"""Validate a single cropped-image transcription without guessing between targets."""
from __future__ import annotations

import json
import math
import re

MARKER = "[[HELPIE_QUESTIONS]]"
INSTRUCTION = """
Transcribe every complete mathematical question or expression visible in this crop.
Return only [[HELPIE_QUESTIONS]] followed by JSON of the form
{"complete":true,"candidates":[{"text":"2x+3=11","box":[0.1,0.2,0.8,0.4]}]}.
Boxes are [left,top,right,bottom] in crop-relative coordinates from 0 to 1.
Include each distinct question once. Set complete to false if any reading is
uncertain or cut off. Do not solve the questions or include other text.
"""


def choose(candidates: list, allowed: bool) -> str | None:
    """Choose only an unambiguous, permitted text without changing the input."""
    if not allowed or not isinstance(candidates, list) or len(candidates) != 1:
        return None
    text = candidates[0]
    return text if isinstance(text, str) and text.strip() else None


def choice_number(text):
    match = re.fullmatch(r"\s*(?:choose\s+|select\s+|seç\s+)?([1-8])[.!]?\s*", text or "", re.I)
    return int(match.group(1)) if match else None


def read_candidates(answer: str) -> list | None:
    """Reject incomplete, malformed or out-of-crop readings as a whole."""
    if not isinstance(answer, str) or len(answer) > 8192:
        return None
    value = answer.strip()
    if not value.startswith(MARKER):
        return None
    try:
        data = json.loads(value[len(MARKER):])
    except (ValueError, RecursionError):
        return None
    if not isinstance(data, dict) or data.get("complete") is not True:
        return None
    candidates = data.get("candidates")
    if not isinstance(candidates, list) or not 1 <= len(candidates) <= 8:
        return None
    result = []
    for candidate in candidates:
        if not isinstance(candidate, dict):
            return None
        text, box = candidate.get("text"), candidate.get("box")
        if (not isinstance(text, str) or not 1 <= len(text.strip()) <= 240
                or not isinstance(box, list) or len(box) != 4
                or any(type(n) not in (int, float) or not 0 <= n <= 1
                       or not math.isfinite(n) for n in box)
                or not (box[0] < box[2] and box[1] < box[3])):
            return None
        result.append({"text": text.strip(), "box": tuple(box)})
    return result


def choices_text(candidates):
    """Describe positions without retaining unapproved screen text in history."""
    return "I found multiple questions. Choose one by number:\n" + "\n".join(
        f"{index}. {round((box[0] + box[2]) * 50)}% from left, "
        f"{round((box[1] + box[3]) * 50)}% from top"
        for index, item in enumerate(candidates, 1) for box in [item["box"]]
    )
