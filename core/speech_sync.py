"""Playback-driven presentation state for one answer."""
from __future__ import annotations

import re
import threading


def finish_text_stream(queue, turn, streamed_text, answer, has_presentation):
    """Return the unspoken tail only for a matching, non-visual answer."""
    if has_presentation or streamed_text.strip() != answer.strip():
        queue.cancel(turn)
        return None
    return queue.feed(turn, "", True)


def math_segments(lesson):
    """Use the same presented steps, answer and check as the lesson card."""
    lines = [f"{step['equation']}. {step['why']}" for step in lesson["steps"]]
    answer = (f"Area: {lesson['answer']} {lesson['area_unit']}."
              if "geometry_request" in lesson else "Answer: " + lesson["answer"] + ".")
    lines.extend([answer, "Check: " + lesson["check"]])
    return [(line, [], 1.0) for line in lines]


def _mentions(text, label):
    if not isinstance(label, str) or not label.strip():
        return False
    return re.search(r"(?<!\w)" + re.escape(label.strip()) + r"(?!\w)", text, re.I) is not None


def split_scene_segments(segments, items):
    """Separate spoken lists of scene labels at natural phrase boundaries."""
    labels = [label.get("text", "").strip()
              for item in items if item.get("kind") in {"scene2d", "scene3d"}
              for label in item.get("scene", {}).get("labels", [])
              if isinstance(label.get("text"), str) and label["text"].strip()]
    if not labels:
        return segments
    result = []
    for text, indices, delay in segments:
        hits = []
        for label in set(labels):
            hits.extend(m.span() for m in re.finditer(r"(?<!\w)" + re.escape(label) + r"(?!\w)", text, re.I))
        hits.sort(key=lambda span: (span[0], -span[1]))
        cuts = []
        end = -1
        for start, stop in hits:
            if start < end:
                continue
            if end >= 0:
                gap = text[end:start]
                separator = re.search(r"(?:,\s*(?:and\s+|or\s+)?|\s+(?:and|or)\s+)$", gap, re.I)
                if separator:
                    cut = end + separator.start()
                    if gap[separator.start():].startswith(","):
                        cut += 1
                    if cut > (cuts[-1] if cuts else 0):
                        cuts.append(cut)
            end = stop
        if not cuts:
            result.append((text, indices, delay))
            continue
        bounds = [0, *cuts, len(text)]
        for i, (left, right) in enumerate(zip(bounds, bounds[1:])):
            part = text[left:right].strip()
            if part:
                result.append((part, indices if i == 0 else [], delay / (len(bounds) - 1)))
    return result if len(result) <= 256 else segments


class SpeechPresentation:
    """Track scene labels by the first spoken segment that names them."""

    def __init__(self, segments, items, cancel_event=None):
        self.segments = segments
        self.cancel_event = cancel_event
        self._lock = threading.RLock()
        self._index = -1
        self._done = False
        self._cancelled = False
        self._revision = 0
        self._labels = []
        self._lesson_lengths = []
        self._scene_steps = []
        for item in items:
            self._lesson_lengths.append(len(item.get("steps", []))
                                        if item.get("kind") == "math_lesson" else 0)
            labels = item.get("scene", {}).get("labels", []) if item.get("kind") in {"scene2d", "scene3d"} else []
            elements = (item.get("scene", {}).get("shapes", []) + labels
                        if item.get("kind") == "scene2d" else [])
            self._scene_steps.append(max((e.get("step", 0) for e in elements), default=0))
            self._labels.append([
                next((i for i, (text, _, _) in enumerate(segments) if _mentions(text, label.get("text"))), None)
                for label in labels
            ])
        # Unmentioned labels remain available with the scene. A scene without
        # named labels appears when the first segment starts.
        self._first = [min((i for i in labels if i is not None), default=0) for labels in self._labels]

    def _valid(self):
        return not self._cancelled and not (self.cancel_event and self.cancel_event.is_set())

    def advance(self, index):
        with self._lock:
            if not self._valid() or self._done or not self._index < index < len(self.segments):
                return False
            self._index = index
            self._revision += 1
            return True

    def finish(self):
        with self._lock:
            if not self._valid() or self._done:
                return False
            self._done = True
            self._revision += 1
            return True

    def seek(self, index):
        """Move a lesson display with its controller, including backward moves."""
        with self._lock:
            if not self._valid() or not 0 <= index < len(self.segments):
                return False
            self._index = index
            self._done = False
            self._revision += 1
            return True

    def cancel(self):
        with self._lock:
            self._cancelled = True
            self._done = True
            self._revision += 1

    def snapshot(self):
        with self._lock:
            done = self._done or not self._valid()
            cancelled = self._cancelled or bool(self.cancel_event and self.cancel_event.is_set())
            scenes = []
            for first, labels, lesson_length, scene_steps in zip(
                    self._first, self._labels, self._lesson_lengths, self._scene_steps):
                visible = done or self._index >= first
                scene = {
                    "visible": visible,
                    "labels": [i for i, at in enumerate(labels)
                               if done or (visible and (at is None or at <= self._index))],
                    "active": [i for i, at in enumerate(labels) if not done and at == self._index],
                }
                if lesson_length:
                    scene["step_count"] = (min(lesson_length + 2, self._index + 1)
                                           if cancelled else lesson_length + 2 if done
                                           else min(lesson_length + 2, self._index + 1))
                    scene["step_count"] = max(0, scene["step_count"])
                elif scene_steps:
                    scene["step_count"] = (scene_steps + 1 if done and not cancelled else
                                           max(0, min(scene_steps + 1, self._index + 1)))
                scenes.append(scene)
            return {"revision": self._revision + int(done and not self._done), "done": bool(done), "scenes": scenes}
