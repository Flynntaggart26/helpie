"""Bounded, local-only modifier strokes for the companion overlay."""
from __future__ import annotations

from io import BytesIO
import math
import re
import threading
import time

from PIL import Image

import focus_target

MAX_POINTS = 256
STROKE_SECONDS = 4.0
SELECTION_SECONDS = 30.0
FADE_SECONDS = 2.0
_DEICTIC = re.compile(r"\b(?:this|that|selected|outlined|circled)\b|\b(?:bunun|şunun|sunun|bunu|şunu|sunu|seçtiğim|sectigim)\b", re.I)


def refers_to_selection(text: str) -> bool:
    return bool(_DEICTIC.search(text or ""))


def capture_scope(explicit: bool, loop: tuple | None, consent: bool) -> str:
    """Choose the smallest permitted scope from an already validated closed loop."""
    if not consent:
        return "none"
    if focus_target.valid_box(loop):
        return "region"
    return "full" if explicit else "none"


def region_from_stroke(points, bounds):
    """Accept a single, reasonably closed loop on one display."""
    if len(points) < 8 or not bounds:
        return None
    left, top, right, bottom = bounds
    width, height = right - left, bottom - top
    if width <= 0 or height <= 0 or any(not (left <= x < right and top <= y < bottom) for x, y in points):
        return None
    x1, x2 = min(p[0] for p in points), max(p[0] for p in points)
    y1, y2 = min(p[1] for p in points), max(p[1] for p in points)
    w, h = x2 - x1, y2 - y1
    length = sum(math.dist(a, b) for a, b in zip(points, points[1:]))
    if (w < 24 or h < 18 or w > width * .7 or h > height * .7
            or math.dist(points[0], points[-1]) > max(12, min(w, h) * .25)
            or not 1.1 * (w + h) <= length <= 3.2 * (w + h)):
        return None
    cx, cy = (x1+x2)/2, (y1+y2)/2
    winding = 0.0
    for a, b in zip(points, points[1:] + points[:1]):
        ax, ay, bx, by = a[0]-cx, a[1]-cy, b[0]-cx, b[1]-cy
        if min(math.hypot(ax, ay), math.hypot(bx, by)) < 3:
            return None
        winding += math.atan2(ax*by-ay*bx, ax*bx+ay*by)
    if not .75 * math.tau <= abs(winding) <= 1.25 * math.tau:
        return None
    # Reject crossing segments, which can enclose multiple possible targets.
    def side(a, b, c):
        return (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0])

    segments = list(zip(points, points[1:]))
    for i, (a, b) in enumerate(segments):
        for j in range(i + 2, len(segments)):
            if i == 0 and j == len(segments) - 1:
                continue
            c, d = segments[j]
            if side(a, b, c) * side(a, b, d) < 0 and side(c, d, a) * side(c, d, b) < 0:
                return None
    return (x1, y1, x2, y2)


class ScribbleSession:
    """Track a held gesture and one short-lived, memory-only selection."""

    def __init__(self, clock=time.monotonic):
        self.clock = clock
        self.lock = threading.Lock()
        self.generation = 0
        self._timer = None
        self._ready = threading.Event()
        self._selection = None
        self._invalid_at = None
        self._clear_stroke()

    def _clear_stroke(self):
        self.points = []
        self.bounds = self.window = self.started = None
        self.trail_ended = None
        self.held = False
        self.status = "idle"

    def _discard(self):
        self.generation += 1
        self._selection = None
        self._invalid_at = None
        self._ready.set()
        if self._timer:
            self._timer.cancel()
            self._timer = None

    def cancel(self):
        with self.lock:
            self._discard()
            self._clear_stroke()

    def _expire(self, generation):
        with self.lock:
            if self.generation == generation:
                self._discard()

    def _fresh(self):
        if self._selection and self.clock() - self._selection["closed"] >= SELECTION_SECONDS:
            self._discard()
        if self._invalid_at is not None and self.clock() - self._invalid_at >= SELECTION_SECONDS:
            self._discard()
        return self._selection

    def _invalidate(self, now):
        self._discard()
        self._invalid_at = now
        self.status = "invalid"

    def sample(self, point, bounds, chord, escape=False, window=None, shortcut=False):
        with self.lock:
            now = self.clock()
            completed = None
            self._fresh()
            if escape or shortcut:
                self._discard()
                self._clear_stroke()
                self.held = bool(chord)
            elif chord and not self.held:
                # Each new hold owns its own gesture. A stationary hold must
                # never claim a crop from an earlier hold.
                self._discard()
                self._clear_stroke()
                self.held = True
                self.started = now
                self.bounds = tuple(bounds) if bounds else None
                self.window = window
                self.status = "drawing" if self.bounds and point and window else "invalid"
                if self.status == "drawing":
                    self.points = [tuple(point)]
            elif chord and self.held and self.status == "drawing":
                if (not point or not bounds or tuple(bounds) != self.bounds or window != self.window
                        or now - self.started > STROKE_SECONDS or len(self.points) >= MAX_POINTS):
                    self.trail_ended = now
                    self._invalidate(now)
                elif math.dist(self.points[-1], point) >= 3:
                    if self._selection:
                        self._discard()
                    self.points.append(tuple(point))
                    region = region_from_stroke(self.points, self.bounds)
                    if region:
                        self._discard()
                        completed = self.generation
                        self._ready = threading.Event()
                        self._selection = {"generation": completed, "status": "selected",
                                           "bounds": self.bounds, "region": region,
                                           "window": self.window, "closed": now, "claimed": False}
                        self._timer = threading.Timer(SELECTION_SECONDS, self._expire, (completed,))
                        self._timer.daemon = True
                        self._timer.start()
                        self.status = "selected"
                        self.trail_ended = now
            elif chord and self.held and self.status == "selected":
                # Movement away from the closure starts another stroke. Do
                # not let that motion claim the first loop or capture again.
                region = self._selection["region"] if self._selection else None
                limit = max(24, (region[3] - region[1]) * .65) if region else 0
                if (not region or not point or not bounds or tuple(bounds) != self.bounds
                        or window != self.window or math.dist(self.points[0], point) > limit):
                    self._invalidate(now)
                    self.trail_ended = now
            elif not chord and self.held:
                if self.status == "drawing" and len(self.points) > 1:
                    self._invalidate(now)
                    self.trail_ended = now
                elif self.status == "invalid" and self._invalid_at is None:
                    self._invalidate(now)
                self.held = False
                self.started = None
                if self.status == "drawing":
                    self._clear_stroke()
            selected = self._fresh()
            age = now - self.trail_ended if self.trail_ended is not None else 0
            if not self.held and self.status == "selected" and not selected:
                self._clear_stroke()
            status = self.status if self.status != "idle" else ("selected" if selected else "idle")
            points = self.points if self.status == "drawing" or (self.trail_ended is not None and age < FADE_SECONDS) else []
            return {"status": status, "bounds": self.bounds or (selected or {}).get("bounds"),
                    "points": list(points), "opacity": max(0, 1 - age / FADE_SECONDS) if self.trail_ended is not None else 1,
                    "claimed": bool(selected and selected["claimed"]), "completed_generation": completed}

    def selection_for_binding(self, generation):
        with self.lock:
            selected = self._fresh()
            if not selected or self.generation != generation:
                return None
            return {k: selected[k] for k in ("generation", "status", "bounds", "region", "window")}

    def bind_capture(self, generation, crop, info):
        with self.lock:
            selected = self._fresh()
            if not selected or self.generation != generation:
                return False
            if crop and info:
                selected["crop"] = crop
                selected["frame_info"] = info
            else:
                selected["failed"] = True
            self._ready.set()
            return bool(crop and info)

    def valid(self, generation):
        with self.lock:
            return bool(self._fresh() and self.generation == generation)

    def claim(self):
        with self.lock:
            selected = self._fresh()
            if self._invalid_at is not None:
                return {"status": "invalid", "generation": self.generation}
            if self.held and self.status == "drawing" and len(self.points) > 1:
                return {"status": "invalid", "generation": self.generation}
            if not selected:
                return None
            if selected["claimed"]:
                return {"status": "invalid", "generation": None}
            selected["claimed"] = True
            generation, ready = self.generation, self._ready
        # Pointer polling never waits for capture. Only the requesting turn waits.
        ready.wait(5.0)
        with self.lock:
            selected = self._fresh()
            if not selected or self.generation != generation or not selected.get("crop"):
                return {"status": "invalid", "generation": generation}
            result = {k: selected[k] for k in ("generation", "status", "bounds", "region", "window",
                                               "crop", "frame_info")}
            result["valid"] = lambda: self.valid(generation)
            return result

    def finish(self, selection):
        with self.lock:
            if selection and selection.get("generation") == self.generation:
                held = self.held
                self._discard()
                self._clear_stroke()
                # Wait for a physical release before accepting another hold.
                self.held = held


def crop_frame(image: bytes, selection: dict, display_bounds):
    """Crop an already-consented primary frame, rejecting mismatched displays."""
    if (not selection or selection.get("status") != "selected" or not display_bounds
            or tuple(selection.get("bounds") or ()) != tuple(display_bounds)):
        return None
    bounds = focus_target.valid_box(display_bounds)
    region = focus_target.valid_box(selection.get("region"))
    if not bounds or not region:
        return None
    left, top, right, bottom = bounds
    x1, y1, x2, y2 = region
    if not (left <= x1 < x2 <= right and top <= y1 < y2 <= bottom):
        return None
    try:
        with Image.open(BytesIO(image)) as frame:
            if frame.format != "PNG" or frame.width * frame.height > 8 * 1024 * 1024:
                return None
            w, h = right - left, bottom - top
            if abs(frame.width * h - frame.height * w) > max(w, h):
                return None
            box = (round((x1-left)*frame.width/w), round((y1-top)*frame.height/h),
                   round((x2-left)*frame.width/w), round((y2-top)*frame.height/h))
            if box[2] <= box[0] or box[3] <= box[1]:
                return None
            out = BytesIO()
            frame.crop(box).save(out, format="PNG")
            return out.getvalue()
    except (OSError, ValueError, ZeroDivisionError, Image.DecompressionBombError):
        return None


def map_items(items, selection):
    """Map validated crop-relative visual coordinates back to the full display."""
    stamps = selection.get("projection_stamps")
    mapped = []
    for item in items:
        copy = dict(item)
        for x, y in (("x", "y"), ("x1", "y1"), ("x2", "y2")):
            if x in copy or y in copy:
                point = focus_target.project(selection, (copy.get(x), copy.get(y)), stamps)
                if point is None:
                    return []
                copy[x], copy[y] = point
        origin = focus_target.project(selection, (0, 0), stamps)
        corner = focus_target.project(selection, (1, 1), stamps)
        if origin is None or corner is None:
            return []
        sx, sy = corner[0] - origin[0], corner[1] - origin[1]
        if "width" in copy:
            copy["width"] *= sx
        if "height" in copy:
            copy["height"] *= sy
        mapped.append(copy)
    return mapped
