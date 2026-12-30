"""Local web server + JSON API for the Helpie UI."""
from __future__ import annotations

import itertools
import base64
import ctypes
import hmac
import json
import mimetypes
import os
import re
import socket
import textwrap
import threading
import time
import traceback
import uuid
import unicodedata
from contextlib import nullcontext
from ctypes import wintypes
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Optional
from urllib.parse import parse_qs, urlparse

import actions
import action_policy
import approval_drafts
import audit
import autostart
import config
import desktop_guard
import desktop_plan
import desktop_inspection
import file_review
import history
import llm
import memory
import math_teaching
import teaching_profile
import geometry_steps
import plugins
import reminders
import recycle_broker
import routines
import screen_grounding
import scribble
import focus_question
import lesson_session
import lesson_recall
import speech_sync
import suggestion_policy
import shell as desktop_shell
import updater
import visual_notes
import note_scene
import viewport_guard
import windows_file_identity
from brain import (Brain, SCENE_PROTOCOL, VISUAL_SCHEMA_VERSION, VISUAL_RESPONSE_MARKER,
                   is_plain_information_request,
                   _parse_visual_response, _sample_graph, current_screen_request, selection_applies, selection_allowed)
from voice import Listener, SentenceQueue, Speaker, WakeWordListener, choose_locale, list_microphones

ROOT = config.APP_DIR
UI_DIR = ROOT / "ui"
MAX_REQUEST_BODY = 1_048_576


def retry_delay(attempt: int) -> float:
    """Return the bounded delay in seconds for a health retry."""
    return (.5, 1., 2., 4., 8.)[max(0, min(attempt, 4))]


def _drawing_normalize(text):
    normalized = unicodedata.normalize("NFKD", text.casefold().replace("ı", "i"))
    return "".join(c for c in normalized if not unicodedata.combining(c))


def _drawing_contextual(text):
    if current_screen_request(text):
        return True
    return bool(re.search(
        r"\b(?:(?:my|this|your|the current|the visible) (?:screen|display)|"
        r"(?:on|in|from|of) the (?:screen|display)|"
        r"(?:selected|highlighted) (?:text|region|area|object|part|item)|"
        r"(?:my|the|this) selection|ekrandaki\w*|ekranimdaki\w*|ekranima|ekranimda|"
        r"ekrana|secili\s+\w+|sectigim\s+\w+)\b", text, re.I))


_THREE_D = r"(?:3\s*[- ]?\s*[db]|three[- ]dimensional|(?:uc|3) boyutlu)"
_TWO_D = r"(?:2\s*[- ]?\s*[db]|two[- ]dimensional|(?:iki|2) boyutlu)"


def _unsafe_visual_input(text):
    return bool(re.search(
        r"(?:[a-z][a-z0-9+.-]*://|(?:javascript|data|file):|www\.|[a-z]:[\\\\/]|"
        r"(?:^|\s)(?:/[a-z_][\w./-]*|\\\\)|\x60{3}|<script\b)", text or "", re.I))


def _drawing_dimension(text):
    if re.search(r"\b(?:in|as)\s+(?:" + _THREE_D + r"|(?:three|3) dimensions)\b", text):
        return "3d"
    if re.search(r"\b(?:in|as)\s+(?:" + _TWO_D + r"|(?:two|2) dimensions)\b", text):
        return "2d"
    if re.search(r"\bmodel(?:inin|in|lerinin)\s+(?:sema\w*|diyagram\w*|diagram\w*|cizim\w*)\b", text):
        return "2d"
    # The subject after "of" can itself be a 3D object in a 2D diagram.
    head = re.split(r"\b(?:of|about|for|depicting)\b", text, maxsplit=1)[0]
    if re.search(r"\b" + _TWO_D + r"\b", head):
        return "2d"
    if re.search(r"\b" + _THREE_D + r"\b", head):
        if re.search(r"\b" + _THREE_D + r"\s+(?:printers?|printing|glasses|cinema|yazici\w*|baski\w*)\b", head):
            return "2d"
        return "3d"
    return None


def graph_mode(text):
    """Identify an affirmative standalone graph request and its dimension."""
    text = (text or "").strip()
    normalized = _drawing_normalize(text)
    if not text or len(text) > 1000 or _drawing_contextual(normalized) or _unsafe_visual_input(text):
        return None
    if re.search(r"\b(?:don['’]?t|do not|never|not to|no need|cizme\w*)\b", normalized):
        return None
    english = re.match(
        r"^\s*(?:(?:please|hey)\s+|(?:can|could|would|will) you\s+(?:please\s+)?|i (?:want|need) you to\s+)*"
        r"(?:draw|plot|generate|create|make)\s+(?:(?:an?|the)\s+)?"
        r"(?:(?:" + _THREE_D + "|" + _TWO_D + r")\s+)?(?:graph|plot|surface plot)\b|"
        r"^\s*(?:please\s+)?plot\s+(?:y\s*=|z\s*=|f\(x(?:\s*,\s*y)?\)\s*=|x\b)", normalized)
    turkish = re.fullmatch(
        r"\s*(?:(?:lutfen|bana)\s+)*(?:[^\n]{0,80}\s+)?"
        r"(?:grafik(?:i|ini)?|grafig(?:i|ini))\s*"
        r"(?:(?:" + _THREE_D + "|" + _TWO_D + r")\s+)?ciz(?:er misin|ebilir misin)?[.!?\s]*", normalized)
    if not english and not turkish:
        return None
    if re.match(r"\s*(?:please\s+)?plot\s+(?:z\s*=|f\(x\s*,\s*y\))", normalized):
        return "3d"
    if re.search(r"\b(?:in|as)\s+(?:" + _THREE_D + r"|(?:three|3) dimensions)\b", normalized):
        return "3d"
    return _drawing_dimension(normalized) or "2d"


def standalone_graph_request(text: str) -> bool:
    return graph_mode(text) is not None


def drawing_mode(text: str) -> str | None:
    """Recognize affirmative, standalone drawing commands in English and Turkish."""
    text = (text or "").strip()
    if not text or len(text) > 1000 or _drawing_contextual(_drawing_normalize(text)):
        return None
    normalized = _drawing_normalize(text)
    if re.search(r"\b(?:don['’]?t|do not|never|not to|no need|cizme|cizmeyin|gosterme|olusturma)\b", normalized):
        return None
    dimension = _drawing_dimension(normalized)
    english = re.match(
        r"^(?:(?:please|hey|helpie)\s+|(?:can|could|would|will) you\s+(?:please\s+)?|"
        r"i (?:want|need) you to\s+)*"
        r"(?:(?:draw|illustrate|visualize|create|generate|make|model)\s+|show(?: me)?\s+)(.+)", normalized)
    turkish = re.fullmatch(
        r"(?:(?:lutfen|bana)\s+)*(.{1,150}?)\s+"
        r"(?:ciz|goster|olustur|modelle)(?:er misin|ebilir misin|ar misin|abilir misin)?"
        r"(?:\s+lutfen)?[.!?\s]*",
        normalized)
    plot = re.match(r"^(?:(?:please|hey)\s+|(?:can|could|would|will) you\s+(?:please\s+)?|"
                    r"i (?:want|need) you to\s+)*plot\s+", normalized)
    if (english or turkish or plot) and _unsafe_visual_input(text):
        return "invalid"
    if standalone_graph_request(text):
        return None
    if english:
        verb = normalized[english.start():english.start(1)].strip()
        subject = english.group(1)
        if re.match(r"(?:me\s+)?(?:an?\s+)?(?:conclusions?|attention|comparisons?|distinctions?|"
                    r"parallels|parallels?\s+(?:between|with|to)|blank|"
                    r"breath|breathing|inspiration|bath|curtains?|funds|cards?|from|on|upon|"
                    r"equations?|formulas?|geometry)\b", subject):
            return None
        if (re.search(r"\b(?:show|create|generate|make)\b", verb)) and not (
                dimension or re.search(r"\b(?:diagram|drawing|illustration|model|chart|picture|sketch)\b", subject)):
            return None
        output = re.split(r"\b(?:of|about|for|depicting|showing|illustrating|representing)\b",
                          subject, maxsplit=1)[0].strip(" .!?")
        model_output = bool(re.search(r"\bmodel$", output) or re.search(r"\bmodel$", verb))
        return dimension or ("3d" if model_output else "2d")
    if turkish:
        model_output = bool(re.search(r"\bmodel(?:i|ini|ler|leri|lerini)?$", turkish.group(1)))
        return dimension or ("3d" if model_output else "2d")
    return None


def standalone_scene_request(text: str) -> bool:
    return drawing_mode(text) == "3d"


_drawing_slots = threading.BoundedSemaphore(2)


def _drawing_chat(llm, prompt, cancel_event=None):
    """Bound concurrent isolated requests and discard results after cancellation."""
    if cancel_event is not None and cancel_event.is_set():
        return None
    if not _drawing_slots.acquire(blocking=False):
        return None
    done, result = threading.Event(), []

    def run():
        try:
            import copy
            isolated = copy.copy(llm)
            isolated.history = []
            isolated.memory_text = ""
            isolated._visual_protocol = True
            isolated._visual_output_tokens = 2400
            isolated._visual_cancel = cancel_event
            if cancel_event is None or not cancel_event.is_set():
                result.append(isolated.chat(prompt))
        except Exception:
            pass
        finally:
            _drawing_slots.release()
            done.set()

    threading.Thread(target=run, daemon=True).start()
    deadline = time.monotonic() + 240
    while not done.wait(.05):
        if (cancel_event is not None and cancel_event.is_set()) or time.monotonic() >= deadline:
            return None
    if cancel_event is not None and cancel_event.is_set():
        return None
    return result[0] if result else None


def _drawing_payload(reply, marker, validator):
    if not isinstance(reply, str) or len(reply) > note_scene.MAX_SCENE_BYTES:
        raise ValueError("Invalid drawing response.")
    answer, found, raw = reply.partition(marker)
    if not found:
        raise ValueError("Missing drawing.")
    raw = raw.strip()
    fenced = re.fullmatch(r"```(?:json)?\s*(.*?)\s*```", raw, re.S | re.I)

    def pairs(items):
        result = {}
        for key, value in items:
            if key in result:
                raise ValueError("Duplicate drawing field.")
            result[key] = value
        return result

    answer = answer.strip()
    if len(answer) > 1000 or re.search(r"(?:[a-z][a-z0-9+.-]*://|(?:javascript|data|file):|"
                                       r"www\.|[a-z]:[\\/]|\x60{3}|<script\b)", answer, re.I):
        raise ValueError("Invalid drawing explanation.")
    scene = validator(json.loads(fenced.group(1) if fenced else raw, object_pairs_hook=pairs))
    if any(re.search(r"[a-z]:[\\\\/]|(?:^|\s)(?:/|\\\\)|[<>]", label["text"], re.I)
           for label in scene["labels"]):
        raise ValueError("Invalid drawing label.")
    return answer, scene


def generate_paper_diagram(llm, text, cancel_event=None):
    if cancel_event is not None and cancel_event.is_set():
        return "", []
    if not llm.available:
        if re.fullmatch(r"\s*(?:please )?draw (?:a |the )?(?:diagram of (?:the )?)?water cycle[.!?\s]*", text, re.I):
            return "The water cycle includes evaporation, condensation, precipitation and collection.", [
                {"kind": "scene2d", "scene": note_scene.water_cycle_diagram()}]
        return "Drawing creation needs a configured AI provider in Settings.", []
    prompt = (
        "Create a clear labeled educational 2D diagram of the requested subject. Answer briefly in English, "
        "then append [[HELPIE_DIAGRAM]] followed by JSON only. Schema: "
        '{"version":1,"shapes":[{"kind":"rect","x":0.1,"y":0.2,"width":0.3,"height":0.2,'
        '"color":"#24465c","fill":"#dce9f0"},{"kind":"arrow","points":[[0.4,0.3],[0.7,0.3]],'
        '"color":"#3984af"}],"labels":[{"text":"Input","x":0.15,"y":0.3,"color":"#24465c"}]}. '
        "Shapes: rect or ellipse with x,y,width,height,color,fill. line or arrow with two points and color. "
        "curve with 3 or 4 Bezier points and color. polygon with 3 to 12 points, color and fill. "
        "Coordinates range 0 to 1, origin top left. Use up to 96 shapes and 64 labels. "
        "Use topic-specific shapes, connectors and short English labels. Never include code, URLs, files or "
        "extra fields. If unable to represent the subject, explain briefly without the marker. Request: " + text[:1000])
    try:
        answer, scene = _drawing_payload(_drawing_chat(llm, prompt, cancel_event), "[[HELPIE_DIAGRAM]]",
                                        note_scene.validate_diagram)
        return answer or "Here is your labeled diagram.", [{"kind": "scene2d", "scene": scene}]
    except (ValueError, TypeError, RecursionError, UnicodeError):
        return "I could not create a valid diagram. Try a simpler subject or check your provider.", []


def _schematic_subject(text):
    """Recognize only standalone requests for the supported fallback subjects."""
    normalized = _drawing_normalize(text)
    subject = r"(atom|cone|heart)"
    dimension = r"(?:3\s*[- ]?\s*d|three[- ]dimensional)"
    prefix = r"(?:(?:please |(?:can|could|would|will) you (?:please )?)?)(?:show(?: me)?|draw|create|make|model) "
    patterns = (
        rf"{prefix}(?:an? |the )?{dimension} (?:model of (?:an? |the )?)?{subject}",
        rf"{prefix}(?:an? |the )?(?:model of (?:an? |the )?)?{subject} (?:in|as) {dimension}",
    )
    for pattern in patterns:
        match = re.fullmatch(pattern + r"[.!?\s]*", normalized)
        if match:
            return match.group(1)
    match = re.fullmatch(
        r"(?:(?:lutfen|bana) )*(atom(?:u|unu)?|koni(?:yi)?|kalb(?:i|ini)?|kalp) "
        r"(?:uc|3) boyutlu (?:goster|ciz|olustur)[.!?\s]*", normalized)
    if match:
        word = match.group(1)
        return "atom" if word.startswith("atom") else "cone" if word.startswith("koni") else "heart"
    return None


def _schematic_fallback(subject):
    explanations = {
        "atom": "The nucleus is central. The surrounding paths are illustrative, and do not show actual electron trajectories.",
        "cone": "A cone has a circular base and an apex. The dashed line shows its height.",
        "heart": "The four chambers are shown with arrows from each atrium to its ventricle. The layout is simplified.",
    }
    return (f"Here is a 2D schematic of the {subject}. " + explanations[subject],
            [{"kind": "scene2d", "scene": note_scene.schematic_diagram(subject)}])


def generate_paper_scene(llm, text: str, cancel_event=None) -> tuple[str, list[dict]]:
    if cancel_event is not None and cancel_event.is_set():
        return "", []
    if re.fullmatch(
        r"(?:(?:please |(?:can|could|would|will) you (?:please )?)?"
        r"(?:show(?: me)? |draw(?: me)? |create |make )(?:an? )?(?:3\s*[- ]?\s*d|three[- ]dimensional) "
        r"(?:(?:anatomy |anatomical )?shark|model of (?:an? )?shark)(?: model| anatomy)?"
        r"|(?:(?:lutfen|bana) )*kopek\s*balig(?:ini|i)? (?:uc|3) boyutlu (?:goster|ciz|olustur))"
        r"[.!?\s]*", _drawing_normalize(text)):
        return ("Here is a rotatable shark anatomy illustration. The labels identify the dorsal fin, "
                "pectoral fin, gill slits, eye and caudal fin.",
                [{"kind": "scene3d", "scene": note_scene.shark_scene()}])
    subject = _schematic_subject(text)
    if not llm.available:
        if subject:
            return _schematic_fallback(subject)
        return "3D scene creation needs a configured AI provider in Settings.", []
    marker = "[[HELPIE_SCENE]]"
    prompt = SCENE_PROTOCOL + " Request: " + text[:1000]
    try:
        answer, scene = _drawing_payload(_drawing_chat(llm, prompt, cancel_event), marker, note_scene.validate_scene)
        if cancel_event is not None and cancel_event.is_set():
            return "", []
        scene = note_scene.checked_scene(scene, subject or "")
        if scene is None:
            if subject:
                return _schematic_fallback(subject)
            return "I could not represent that reliably as a 3D scene. Try a simpler subject.", []
        return answer.strip() or "Here is your 3D illustration.", [{"kind": "scene3d", "scene": scene}]
    except (ValueError, TypeError, RecursionError, UnicodeError):
        if cancel_event is not None and cancel_event.is_set():
            return "", []
        if subject:
            return _schematic_fallback(subject)
        return "I could not represent that reliably as a 3D scene. Try a simpler subject.", []


def generate_paper_graph(llm, text: str, cancel_event=None) -> tuple[str, list[dict]]:
    if _unsafe_visual_input(text):
        return "Please describe the subject in words without including code, links or file paths.", []
    if graph_mode(text) == "3d":
        return "A 3D graph is not supported yet. I can draw a 2D graph if you provide a function of x.", []
    if not llm.available:
        return "Graph creation needs a configured AI provider in Settings.", []
    prompt = ("Create the requested mathematical graph using text only. Do not access a screen or use tools. "
              "Explain briefly, then append " + VISUAL_RESPONSE_MARKER +
              ' followed by JSON in this form: {"version":1,"items":[{"kind":"graph",'
              '"x":0.1,"y":0.1,"width":0.8,"height":0.8,"expression":"x^2"}]}. '
              "Use a bounded mathematical expression in x with ^ for powers. Request: " + text[:1000])
    reply = _drawing_chat(llm, prompt, cancel_event)
    answer, items = _parse_visual_response(reply or "")
    graphs = [item for item in items if item.get("kind") == "graph"]
    return (answer, graphs) if graphs else ("I could not create a valid graph. Please try again.", [])
_desktop_indicator_lock = threading.Lock()


def _math_card_items(lesson):
    items = [lesson]
    scene = geometry_steps.scene_for_lesson(lesson)
    if scene:
        items.append(scene)
        return items
    expression = math_teaching.graph_expression(lesson)
    if expression:
        try:
            segments, bounds = _sample_graph(expression, with_bounds=True)
            items.append({"kind": "graph", "x": .1, "y": .1, "width": .8, "height": .7,
                          "expression": expression, "segments": segments, "y_range": bounds})
        except (ValueError, ArithmeticError, OverflowError):
            pass
    return items


def _math_segments(lesson):
    return speech_sync.math_segments(lesson)


def _geometry_segments(answer):
    return [(line, [], 1.0) for line in re.split(r"(?<=\.)\s+", answer) if line]


def _explanation_segments(answer, links):
    """Associate marks only with unambiguous spans in the answer."""
    answer = answer or ""
    if len(answer) > 32000:
        return []
    spans = []
    for match in re.finditer(r".+?(?:[.!?…](?=\s|$)|$)", answer, re.S):
        start, end = match.span()
        while start < end:
            while start < end and answer[start].isspace():
                start += 1
            if start == end:
                break
            stop = end
            if stop - start > 220:
                stop = answer.rfind(" ", start + 1, start + 221)
                if stop <= start:
                    stop = start + 220
            spans.append((start, stop))
            start = stop
            if len(spans) > 256:
                return []
    locations = []
    for phrase, index in links:
        if not phrase:
            continue
        start = answer.find(phrase)
        if start >= 0 and start == answer.rfind(phrase):
            locations.append((start, start + len(phrase), index))
    segments = []
    for start, end in spans:
        piece = answer[start:end].strip()
        # A phrase can cross a sentence or length boundary. Its unique start
        # determines the segment that reveals the mark.
        indices = [index for left, _right, index in locations if start <= left < end]
        segments.append((piece, indices, max(.8, min(5.0, len(piece.split()) * .30))))
    # Keep even late segments reachable within the annotation lifetime.
    total = sum(delay for _, _, delay in segments)
    if total > 10:
        segments = [(piece, indices, delay * 10 / total) for piece, indices, delay in segments]
    return segments


def _hide_desktop_indicator_when_finished(app) -> None:
    while (app.desktop_actions.status()["state"] in {"armed", "stopping"}
           or app.desktop_tasks.status()["state"] in {"running", "stopping"}):
        time.sleep(0.1)
    with _desktop_indicator_lock:
        if (app.desktop_actions.status()["state"] not in {"armed", "stopping"}
                and app.desktop_tasks.status()["state"] not in {"running", "stopping"}):
            desktop_shell.request("hide-desktop-action")


def _confirm_desktop_action(app, token):
    if not os.environ.get("HELPIE_CONTROL_TOKEN", "").strip():
        raise RuntimeError("A visible desktop stop control requires the desktop shell.")
    with _desktop_indicator_lock:
        if (app.desktop_actions.status()["state"] in {"armed", "stopping"}
                or app.desktop_tasks.status()["state"] in {"running", "stopping"}):
            raise ValueError("A desktop action is already running.")
        app.desktop_indicator_mode = "action"
        app.desktop_indicator_ready.clear()
        if not desktop_shell.request("desktop-action") or not app.desktop_indicator_ready.wait(4):
            desktop_shell.request("hide-desktop-action")
            raise RuntimeError("Could not show the desktop action stop control.")
        try:
            status = app.desktop_actions.confirm(token)
        except ValueError:
            desktop_shell.request("hide-desktop-action")
            raise
        threading.Thread(target=_hide_desktop_indicator_when_finished, args=(app,), daemon=True,
                         name="helpie-desktop-indicator").start()
        return status


def _confirm_desktop_task(app, token):
    """Show a non-activating stop control before consuming the task approval."""
    if not desktop_shell.available():
        raise RuntimeError("A visible desktop stop control requires the desktop shell.")
    with _desktop_indicator_lock:
        if (app.desktop_actions.status()["state"] in {"armed", "stopping"}
                or app.desktop_tasks.status()["state"] in {"running", "stopping"}):
            raise ValueError("A desktop task is already running.")
        app.desktop_indicator_mode = "task"
        app.desktop_indicator_previous_task_id = app.desktop_tasks.status()["task_id"]
        app.desktop_indicator_ready.clear()
        if not desktop_shell.request("desktop-action") or not app.desktop_indicator_ready.wait(4):
            desktop_shell.request("hide-desktop-action")
            raise RuntimeError("Could not show the desktop task stop control.")
        try:
            status = app.desktop_tasks.start(token, app.desktop_plan_drafts)
        except Exception:
            desktop_shell.request("hide-desktop-action")
            raise
        threading.Thread(target=_hide_desktop_indicator_when_finished, args=(app,), daemon=True,
                         name="helpie-desktop-task-indicator").start()
        return status


def _desktop_escape_pressed(app):
    """Clear the visible frame when the active task's Escape monitor stops."""
    try:
        pressed = desktop_inspection.escape_pressed()
    except Exception:
        app.clear_visual_annotations()
        raise
    if pressed:
        app.clear_visual_annotations()
    return pressed


VOICES = [
    {"id": "en-US-AriaNeural", "label": "Aria — English (US, female)"},
    {"id": "en-US-GuyNeural", "label": "Guy — English (US, male)"},
    {"id": "en-US-JennyNeural", "label": "Jenny — English (US, female)"},
    {"id": "en-US-AvaMultilingualNeural", "label": "Ava — multilingual (female)"},
    {"id": "en-US-EmmaMultilingualNeural", "label": "Emma — multilingual (female)"},
    {"id": "en-US-AndrewMultilingualNeural", "label": "Andrew — multilingual (male)"},
    {"id": "en-US-BrianMultilingualNeural", "label": "Brian — multilingual (male)"},
    {"id": "en-GB-SoniaNeural", "label": "Sonia — English (UK)"},
    {"id": "en-GB-RyanNeural", "label": "Ryan — English (UK)"},
    {"id": "en-GB-LibbyNeural", "label": "Libby — English (UK)"},
    {"id": "tr-TR-EmelNeural", "label": "Emel — Turkish"},
    {"id": "tr-TR-AhmetNeural", "label": "Ahmet — Turkish"},
]

LANGUAGES = [
    {"id": "groq-auto", "label": "Turkish + English (Groq multilingual)"},
    {"id": "en-US", "label": "English (US)"},
    {"id": "en-GB", "label": "English (UK)"},
    {"id": "tr-TR", "label": "Turkish"},
]

REMOVABLE_CREDENTIALS = frozenset({"api_key", "openai_key", "groq_speech_key", "wake_word_access_key"})


# --------------------------------------------------------------------------- #
#  Event bus (UI polls this)
# --------------------------------------------------------------------------- #
class TurnMetrics:
    """Bounded, content-free timing for the most recently started turns."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._turns: dict[int, dict[str, int]] = {}
        self._ids = itertools.count(1)
        self._requests = 0

    def begin(self) -> int:
        with self._lock:
            turn = next(self._ids)
            self._record(turn, "start", time.monotonic_ns() // 1_000_000)
            return turn

    def _record(self, turn: int, stage: str, ms: int) -> None:
        if stage not in {"start", "text", "audio", "done"}:
            return
        if turn not in self._turns:
            if stage != "start":
                return
            self._turns[turn] = {}
            if len(self._turns) > 100:
                del self._turns[next(iter(self._turns))]
        self._turns[turn].setdefault(stage, ms)

    def mark(self, turn: int, stage: str, ms: int) -> None:
        with self._lock:
            self._record(turn, stage, ms)

    def request(self) -> None:
        with self._lock:
            self._requests += 1

    def summary(self) -> dict:
        with self._lock:
            stages = next(reversed(self._turns.values()), {})
            start = stages.get("start")
            def elapsed(stage):
                end = stages.get(stage)
                return max(0, end - start) if end is not None and start is not None else None
            return {"first_ms": elapsed("text"), "audio_ms": elapsed("audio"),
                    "total_ms": elapsed("done"), "turns": len(self._turns),
                    "requests": self._requests}


class EventBus:
    def __init__(self) -> None:
        self._items: list[dict] = []
        self._lock = threading.Lock()
        self._seq = itertools.count(1)

    def push(self, event: dict) -> int:
        with self._lock:
            event_id = next(self._seq)
            self._items.append({"id": event_id, **event})
            if len(self._items) > 400:
                self._items = self._items[-250:]
            return event_id

    def since(self, after: int) -> list[dict]:
        with self._lock:
            return [item for item in self._items if item["id"] > after]

    def last_id(self) -> int:
        with self._lock:
            return self._items[-1]["id"] if self._items else 0


# --------------------------------------------------------------------------- #
# --------------------------------------------------------------------------- #
#  Application
# --------------------------------------------------------------------------- #
class App:
    def __init__(self) -> None:
        self.cfg = config.load()
        if self.cfg.get("screen_capture_target") not in {"picker", "region"}:
            # Older monitor/window choices are replaced with the native
            # per-request picker, which requires a fresh user selection.
            self.cfg["screen_capture_target"] = "picker"
            self.cfg["screen_capture_target_id"] = ""
        self._no_voice = os.environ.get("HELPIE_NO_VOICE") == "1"
        self.api_token = os.urandom(32).hex()
        # Public generation marker, independent of the private API token.
        self.session_id = uuid.uuid4().hex
        self.metrics = TurnMetrics()
        self.bus = EventBus()
        self._chat_selection_lock = threading.Lock()
        self.state = "idle"
        self._listen_lock = threading.Lock()
        self._voice_turn_guard = threading.Lock()
        self._voice_cancel: Optional[threading.Event] = None
        self._turns_lock = threading.Lock()
        self._suggestions = suggestion_policy.SuggestionWindow()
        self._dictating = False
        self._active_turns: set[threading.Event] = set()
        self._active_streams: dict[threading.Event, str] = {}
        self._push_to_talk_stop = threading.Event()
        self._push_to_talk_stop.set()
        self._push_to_talk_guard = threading.Lock()
        self._pointer_state_lock = threading.Lock()
        self._pointer_sample_lock = threading.Lock()
        self._pointer_left_down = False
        self._pointer_click_id = 0
        self.scribble = scribble.ScribbleSession()
        self._listening = False
        self._voice_level = 0.0
        self.file_review_drafts = file_review.ReviewDrafts(
            native_reader=windows_file_identity.read_guarded_identity if os.name == "nt" else None)
        self.recycle_broker = recycle_broker.RecycleBroker(verify=lambda _candidate: False)
        self.ui_action_drafts = approval_drafts.ApprovalDrafts()
        self.desktop_plan_drafts = approval_drafts.DesktopPlanDrafts()
        self.desktop_tasks = desktop_guard.DesktopTaskRunner(
            desktop_inspection.DesktopPlanAdapter(actions), audit.desktop_step,
            escape_reader=lambda: _desktop_escape_pressed(self))
        self.window_selections = desktop_inspection.WindowSelections(actions.list_windows, actions._window_pid)
        self.desktop_actions = desktop_inspection.DesktopActions(self.window_selections, audit.log)
        self.desktop_indicator_ready = threading.Event()
        self.desktop_indicator_mode = "action"
        self.desktop_indicator_previous_task_id = None
        self._speech_level: Optional[float] = None
        self._speech_error = ""
        self._speech_error_until = 0.0
        self._closing = False
        self._ollama_status_lock = threading.Lock()
        self._ollama_generation = 0
        self._ollama_status = "disabled"
        self._speaking = False
        self._cloud_voice_active = False
        self._screen_frame_transfer = {"active": False, "remote": False}
        self._live_capture_lock = threading.Lock()
        self._live_capture_last_check = 0.0
        self._live_capture_last_stop = 0.0
        self._live_capture_status = {"state": "off", "active": False, "frame_ready": False,
                                     "target": "", "captured_at_ms": ""}
        self._visual_annotations_lock = threading.Lock()
        self._visual_turn = threading.local()
        self._visual_annotations = {
            "schema_version": VISUAL_SCHEMA_VERSION,
            "revision": 0, "items": [], "expires_at": 0.0,
        }
        self._latest_visual_answer = {"items": [], "expires_at": 0.0}
        self._paper_lock = threading.Lock()
        self._recall_lock = threading.RLock()
        self._paper_answer = None
        self._paper_thread = None
        self._recall_choice = None
        self._paper_answers = {}
        self._paper_note_links = {}
        self._response_cards = {}
        self._card_speech = {}
        self._speech_schedule_lock = threading.RLock()
        self._speech_turn_id = 0
        self._speech_sync_lock = threading.RLock()
        self._speech_sync = None
        self._speech_sync_state = None
        self._turn = 0
        self.server: Optional[ThreadingHTTPServer] = None

        self.speaker = Speaker(
            voice=self.cfg["voice"],
            rate=self.cfg["rate"],
            volume=self.cfg["volume"],
            cloud_consent=bool(self.cfg.get("cloud_tts_consent", False)),
            on_start=self._on_speak_start,
            on_end=self._on_speak_end,
            on_error=self._on_speak_error,
            on_level=self._on_speak_level,
        )
        self.listener = Listener()
        self.wake_word = WakeWordListener(on_wake=self._on_wake_word)
        self.brain = Brain(self.cfg, on_speak=self._speak, on_quit=self.shutdown,
                           on_event=self._on_brain_event)
        self.brain._app = self  # Give brain access to app for plugin commands
        self.history = history.History(recall_enabled=self.cfg.get("lesson_memory_consent") is True)
        self.reminders = reminders.store
        self.reminders.on_fire = self._on_reminder
        self.reminders.start()
        actions.set_background_mode(bool(self.cfg.get("background_apps", True)))
        actions.set_screen_context_consent(bool(self.cfg.get("screen_context_consent", False)))
        actions.set_screen_capture_target(
            str(self.cfg.get("screen_capture_target", "picker")),
            str(self.cfg.get("screen_capture_target_id", "")),
            self.cfg.get("screen_capture_region"),
        )
        # Initialize plugin manager
        self.plugins = plugins.manager
        self.plugins.set_core_api(self)
        self.plugins.load_all()

        self._start_wake_word()
        self.request_ollama_start()

    def request_ollama_start(self) -> str:
        """Schedule an opted-in local startup without blocking the UI server."""
        with self._ollama_status_lock:
            if self.cfg.get("provider") != "ollama" or self.cfg.get("ollama_auto_start") is not True:
                self._ollama_generation += 1
                self._ollama_status = "disabled"
                return self._ollama_status
            if self._ollama_status == "starting":
                return self._ollama_status
            self._ollama_generation += 1
            generation = self._ollama_generation
            url = self.cfg.get("ollama_url", "")
            self._ollama_status = "starting"

        def start():
            with self._ollama_status_lock:
                if generation != self._ollama_generation or self._closing:
                    return
            def authorized():
                with self._ollama_status_lock:
                    return (generation == self._ollama_generation and not self._closing
                            and self.cfg.get("provider") == "ollama"
                            and self.cfg.get("ollama_auto_start") is True
                            and self.cfg.get("ollama_url") == url)
            try:
                status = llm.ensure_local(url, True, authorized=authorized)
            except Exception:
                status = "retry"
            if status == "disabled":
                audit.log("Skipped automatic Ollama startup", source="settings")
            elif status == "ready":
                audit.log("Automatic Ollama startup ready", source="settings")
            else:
                audit.log("Automatic Ollama startup failed", ok=False, source="settings")
            with self._ollama_status_lock:
                if generation == self._ollama_generation:
                    self._ollama_status = status

        threading.Thread(target=start, daemon=True, name="ollama-startup").start()
        return "starting"

    def ollama_status(self) -> str:
        with self._ollama_status_lock:
            return self._ollama_status

    def pointer_position(self) -> Optional[dict]:
        """Return the current cursor position, sampled locally for the overlay."""
        if os.name != "nt":
            return None
        with actions.physical_display_coordinates() as physical:
            if not physical:
                return None
            return self._physical_pointer_position()

    def _physical_pointer_position(self) -> Optional[dict]:
        # Overlay windows poll independently. Serialize the OS reading and
        # stroke update so an older sample cannot arrive after a newer one.
        with self._pointer_sample_lock:
            sample = self._sample_physical_pointer()
        if sample is None:
            return None
        result, generation = sample
        if generation is not None:
            self.clear_visual_annotations()
            threading.Thread(target=self._bind_scribble_frame, args=(generation,), daemon=True).start()
        return result

    def _sample_physical_pointer(self):
        try:
            point = wintypes.POINT()
            if not ctypes.windll.user32.GetCursorPos(ctypes.byref(point)):
                return None
            button_state = int(ctypes.windll.user32.GetAsyncKeyState(0x01))
        except (AttributeError, OSError):
            return None

        left_down = bool(button_state & 0x8000)
        pressed_since_sample = bool(button_state & 0x0001)
        with self._pointer_state_lock:
            if (left_down and not self._pointer_left_down) or pressed_since_sample:
                self._pointer_click_id += 1
            self._pointer_left_down = left_down
            click_id = self._pointer_click_id

        x, y = int(point.x), int(point.y)
        try:
            key = ctypes.windll.user32.GetAsyncKeyState
            # Exclude AltGr, which Windows also reports as Ctrl+Alt.
            chord = self._selection_chord(key) or bool(getattr(self, "_selection_held", lambda: False)())
            # Ctrl+Alt+F9 is the existing dictation shortcut.
            escape = bool(key(0x1B) & 0x8000)
            shortcut = bool(chord and key(0x78) & 0x8000)
            bounds = actions.display_bounds_at(x, y) if chord else None
            window = actions.foreground_window_identity() if chord else None
            stroke = self.scribble.sample((x, y), bounds, chord, escape, window, shortcut)
            generation = stroke.pop("completed_generation", None)
        except (AttributeError, OSError):
            stroke = None
            generation = None
        return {"x": x, "y": y, "click_id": click_id, "scribble": stroke}, generation

    @staticmethod
    def _selection_chord(key):
        ctrl = bool(key(0x11) & 0x8000)
        left_alt = bool(key(0xA4) & 0x8000)
        right_alt = bool(key(0xA5) & 0x8000)
        return bool(ctrl and not right_alt and (
            (not left_alt and key(0x48) & 0x8000)
            or (left_alt and key(0x20) & 0x8000)))

    def _bind_scribble_frame(self, generation):
        crop = info = None
        try:
            def permitted():
                consent = (self.cfg.get("screen_context_consent")
                           and self.cfg.get("companion_live_view_consent"))
                return (scribble.capture_scope(False, (selected or {}).get("region"), consent) == "region"
                        and self.scribble.valid(generation))
            selected = self.scribble.selection_for_binding(generation)
            if not permitted():
                return
            display = actions.foreground_primary_display()
            def owned():
                return (selected and display and selected["bounds"] == tuple(display[1])
                        and selected["window"] == actions.foreground_window_identity()
                        and display == actions.foreground_primary_display()
                        and actions.selected_region_is_owned(selected["window"], selected["region"]))
            if permitted() and owned():
                import shell
                session = shell.live_capture_status(timeout=1.0)
                if session and session.get("companion_active") and permitted() and owned():
                    viewport = viewport_guard.stamp(selected["window"], begin=True, authorized=permitted)
                    if not viewport:
                        return
                    frame = shell.capture_primary_once(timeout=4.5)
                    if frame and permitted() and owned() and viewport_guard.stamp(selected["window"]) == viewport:
                        candidate = scribble.crop_frame(frame[0], selected, display[1])
                        candidate_info = screen_grounding.frame_info(frame[0], frame[1], selected["window"], display)
                        if candidate and candidate_info and permitted() and owned():
                            candidate_info["viewport"] = viewport
                            crop, info = candidate, candidate_info
        except Exception:
            pass
        finally:
            self.scribble.bind_capture(generation, crop, info)

    def overlay_capture_status(self) -> dict:
        """Report readiness without starting capture or reading pixels."""
        off = {"state": "off", "active": False, "frame_ready": False,
               "target": "", "captured_at_ms": ""}
        if not (self.cfg.get("screen_context_consent", False)
                and self.cfg.get("companion_live_view_consent", False)):
            return off
        with self._live_capture_lock:
            now = time.monotonic()
            if now - self._live_capture_last_check >= 1.0:
                self._live_capture_last_check = now
                try:
                    import shell
                    current = shell.live_capture_status()
                except Exception:
                    current = None
                self._live_capture_status = {
                    **off,
                    "state": ("unavailable" if current is None else
                              "ready" if current.get("companion_active") else "off"),
                }
            return dict(self._live_capture_status)


    def set_visual_annotations(self, items: list[dict], duration_ms: int, anchor=None,
                               frame_info=None, signature=None, cancel_event=None, selection=None,
                               viewport=None, hidden_indices=None) -> dict | None:
        duration_ms = max(1000, min(15000, int(duration_ms)))
        with self._visual_annotations_lock:
            if cancel_event is not None and cancel_event.is_set():
                return
            revision = int(self._visual_annotations.get("revision", 0)) + 1
            self._visual_annotations = {
                "schema_version": VISUAL_SCHEMA_VERSION,
                "revision": revision,
                "turn_id": getattr(self, "_speech_turn_id", 0),
                "items": items,
                "anchor": anchor, "original": items, "next_check": 0.0,
                "frame_info": frame_info, "signature": signature,
                "viewport": viewport, "cancel_event": cancel_event,
                "selection": selection,
                "duration_ms": duration_ms,
                "expires_at": time.monotonic() + duration_ms / 1000,
            }
            if hidden_indices:
                self._visual_annotations["visible_indices"] = [
                    index for index in range(len(items)) if index not in hidden_indices]
                self._visual_annotations["expires_at"] = time.monotonic() + 120
            if items:
                self._latest_visual_answer = {
                    "items": items,
                    "expires_at": time.monotonic() + 600,
                }
            return self._visual_annotations

    def latest_visual_answer(self) -> list[dict]:
        with self._visual_annotations_lock:
            current = self._latest_visual_answer
            if current.get("expires_at", 0.0) <= time.monotonic():
                self._latest_visual_answer = {"items": [], "expires_at": 0.0}
                return []
            return list(current.get("items", []))

    def _ensure_speech_sync(self):
        # App initializes these locks before serving requests. This also
        # supports isolated tests that construct an App without __init__.
        if not hasattr(self, "_speech_schedule_lock"):
            self._speech_schedule_lock = threading.RLock()
            self._speech_turn_id = 0
            self._speech_sync_lock = threading.RLock()
            self._speech_sync = None
            self._speech_sync_state = None
        # Some isolated callers construct only the portions of App they need.
        # Initialize the annotation state before a turn clears it.
        with self._speech_schedule_lock:
            if not hasattr(self, "_visual_annotations_lock"):
                self._visual_annotations_lock = threading.Lock()
            if not hasattr(self, "_visual_annotations"):
                self._visual_annotations = {
                    "schema_version": VISUAL_SCHEMA_VERSION, "revision": 0,
                    "items": [], "expires_at": 0.0,
                }

    def _begin_speech_turn(self):
        self._ensure_speech_sync()
        with self._speech_schedule_lock:
            self._close_active_lesson()
            if getattr(self, "_stream_speech_owner", None) is not None:
                self._stream_speech_ticket = None
                self.speaker.stop()
                self._stream_speech_owner = None
            self._speech_turn_id += 1
            self.clear_visual_annotations()
            return self._speech_turn_id

    def _queue_stream_sentence(self, turn_id, sentence, cancel_event):
        """Queue plain chat speech only while this turn still owns the speaker."""
        with self._speech_schedule_lock:
            if (turn_id != self._speech_turn_id or cancel_event.is_set()
                    or getattr(self, "_no_voice", False)):
                return False
            if getattr(self, "_stream_speech_owner", None) != turn_id:
                with self._speech_sync_lock:
                    previous = self._speech_sync
                    self._speech_sync = None
                    self._speech_sync_state = None
                    if previous:
                        previous.cancel()
                if previous:
                    self.speaker.stop()
            pieces = textwrap.wrap(sentence, width=4096) if len(sentence) > 4096 else [sentence]
            ticket = getattr(self, "_stream_speech_ticket", None)
            if ticket is None:
                ticket = {"pending": 0}
                self._stream_speech_ticket = ticket
            self._stream_speech_owner = turn_id
            ticket["pending"] += len(pieces)

            def finished(_index, _success):
                with self._speech_schedule_lock:
                    if getattr(self, "_stream_speech_ticket", None) is not ticket:
                        return
                    ticket["pending"] -= 1
                    if ticket["pending"] <= 0:
                        self._stream_speech_ticket = None
                        self._stream_speech_owner = None

            queued = self.speaker.say_segments(pieces, lambda _: None, finished)
            if queued:
                self._mark_reply_metric("audio")
            else:
                ticket["pending"] -= len(pieces)
                if ticket["pending"] <= 0:
                    self._stream_speech_ticket = None
                    self._stream_speech_owner = None
            return queued

    def _cancel_stream_speech(self, turn_id):
        with self._speech_schedule_lock:
            if getattr(self, "_stream_speech_owner", None) == turn_id:
                self._stream_speech_owner = None
                self._stream_speech_ticket = None
                self.speaker.stop()

    def _close_active_lesson(self):
        session = getattr(self, "_active_lesson", None)
        self._active_lesson = None
        if session:
            session.close()

    def _make_lesson_session(self, plan, lesson):
        def play(index, epoch):
            speaker = getattr(self, "speaker", None)
            if speaker is None:
                return False
            queued = speaker.say_segments(
                [plan.segments[index][0]], lambda _: None,
                lambda _, success: session.finished(index, epoch, success))
            if queued:
                self._mark_reply_metric("audio")
            return queued

        def halt():
            speaker = getattr(self, "speaker", None)
            if speaker is not None:
                speaker.stop()

        def update(index, epoch, mode):
            plan.seek(index)
            if mode == "stop":
                plan.cancel()
            elif mode == "done":
                plan.finish()

        session = lesson_session.LessonSession(len(plan.segments), play, halt, update)
        session.lesson = lesson
        session.card_id = None
        return session

    def card_lesson_progress(self, card_id):
        self._ensure_speech_sync()
        with self._speech_schedule_lock:
            session = getattr(self, "_active_lesson", None)
            return (session.snapshot() if session and session.card_id == card_id
                    and visual_notes.get_live_card(card_id) else None)

    def lesson_control(self, card_id, command, epoch):
        self._ensure_speech_sync()
        with self._speech_schedule_lock:
            session = getattr(self, "_active_lesson", None)
            if not session or session.card_id != card_id or not visual_notes.get_live_card(card_id):
                raise KeyError("Active lesson not found.")
            if command == "explain":
                state = session.command("pause", epoch)
                state["explanation"] = self._lesson_step_explanation(session.lesson, state["index"])
            else:
                state = session.command(command, epoch)
            if state["mode"] == "stop" and self._active_lesson is session:
                self._active_lesson = None
            return state

    @staticmethod
    def _lesson_step_explanation(lesson, index):
        steps = lesson["steps"]
        if index < len(steps):
            step = steps[index]
            previous = steps[index - 1]["equation"] if index else lesson["expression"]
            return (f"Step {index + 1}: Start with {previous}. "
                    f"The next line is {step['equation']}. {step['why']}")
        return ("Answer: " + lesson["answer"] + "." if index == len(steps)
                else "Check: " + lesson["check"])

    def _lesson_followup(self, text):
        # Match only explicit requests about the current step. Ordinary chat
        # continues through the normal turn path.
        if not re.fullmatch(
                r"\s*(?:(?:please\s+)?(?:explain (?:this|the current) step(?: again)?|"
                r"explain (?:it|that) again|why (?:this|that|does that happen))|"
                r"burayı anlamadım|(?:bu|şu|mevcut) adımı (?:tekrar )?(?:açıkla|açıklar mısın)|"
                r"(?:tekrar|yeniden) açıkla(?:r mısın)?|neden (?:böyle|bu şekilde))\s*[.!?]*\s*",
                text, re.I):
            return None
        self._ensure_speech_sync()
        with self._speech_schedule_lock:
            session = getattr(self, "_active_lesson", None)
            if (not session or not session.card_id
                    or getattr(session, "thread", None) != self.history.current
                    or not visual_notes.get_live_card(session.card_id)):
                return None
            state = session.snapshot()
            if state["mode"] == "stop":
                return None
            if state["mode"] == "play":
                state = session.command("pause", state["epoch"])
            self.speaker.stop()
            explanation = self._lesson_step_explanation(session.lesson, state["index"])
            audit.log("Explained a lesson step", source="notes")
            return explanation

    def _recall_request(self, text, thread):
        """Return selected lesson data or a title-based clarification."""
        rows = self.history.lesson_rows(thread)
        data = lesson_recall.context(rows, thread)
        with self._paper_lock:
            pending = getattr(self, "_recall_choice", None)
            self._recall_choice = None
        if pending and pending[0] == thread:
            choice = re.fullmatch(r"\s*([1-6])[.!?]*\s*", text)
            if choice:
                index = int(choice.group(1)) - 1
                allowed = pending[1]
                selected = next((row for row in data if index < len(allowed)
                                 and row["id"] == allowed[index]), None)
                return (lesson_recall.select([selected], "Explain that again") if selected else []), None
            title = " ".join(text.strip().split()).casefold()
            matching = [row for row in data if row["id"] in pending[1]
                        and row["title"].casefold() == title]
            if len(matching) == 1:
                return lesson_recall.select(matching, "Explain that again"), None
        if not lesson_recall.is_followup(text) or not data:
            return [], None
        selected = lesson_recall.select(data, text)
        if not selected:
            return [], None
        if len(selected) == 1:
            return selected, None
        with self._paper_lock:
            self._recall_choice = (thread, [row["id"] for row in selected])
        choices = "; ".join(f"{i}. {row['title']}" for i, row in enumerate(selected, 1))
        return [], "Which lesson do you mean? " + choices

    def _lesson_text_control(self, text):
        """Recognize complete lesson commands only while a card is active."""
        patterns = {
            "pause": r"pause|pause lesson|duraklat|dersi duraklat",
            "play": r"resume|continue|resume lesson|devam et|derse devam et",
            "back": r"back|previous step|go back|geri dön|önceki adım",
            "replay": r"replay|replay step|repeat this step|tekrar oynat|bu adımı tekrarla",
            "stop": r"stop lesson|end lesson|dersi bitir|dersi durdur",
        }
        command = next((key for key, pattern in patterns.items()
                        if re.fullmatch(r"\s*(?:" + pattern + r")[.!?]*\s*", text, re.I)), None)
        if not command:
            return None
        self._ensure_speech_sync()
        with self._speech_schedule_lock:
            session = getattr(self, "_active_lesson", None)
            if (not session or not session.card_id
                    or getattr(session, "thread", None) != self.history.current
                    or not visual_notes.get_live_card(session.card_id)):
                return None
            state = session.snapshot()
            try:
                state = self.lesson_control(session.card_id, command, state["epoch"])
            except (KeyError, lesson_session.StaleLesson):
                return "The lesson has changed. Please try again."
            audit.log("Controlled a lesson", source="notes")
            return {"pause": "Lesson paused.", "play": "Lesson resumed.",
                    "back": "Moved to the previous step.", "replay": "Replaying this step.",
                    "stop": "Lesson stopped."}[command]

    def _schedule_explanation(self, answer, links, cancel_event, plan=None):
        """Serialize replacement and enqueue; callbacks never take this lock."""
        self._ensure_speech_sync()
        with self._speech_schedule_lock:
            turn_id = getattr(self._visual_turn, "speech_turn_id", None)
            if ((turn_id is not None and turn_id != self._speech_turn_id)
                    or (cancel_event and cancel_event.is_set())):
                if plan:
                    plan.cancel()
                state = getattr(self._visual_turn, "annotation_state", None)
                if state and self._visual_annotations is state:
                    self.clear_visual_annotations()
                return True
            return self._schedule_explanation_locked(answer, links, cancel_event, plan)

    def _schedule_explanation_locked(self, answer, links, cancel_event, plan):
        """Advance marks only when the corresponding speech segment starts."""
        with self._speech_sync_lock:
            previous = self._speech_sync
            self._speech_sync = plan
            was_active = bool(previous and not previous.snapshot()["done"])
            if previous:
                previous.cancel()
            old_state = getattr(self, "_speech_sync_state", None)
            if was_active and old_state and self._visual_annotations is old_state:
                self.clear_visual_annotations()
            self._speech_sync_state = None
        # Never acquire the speaker lock while holding the presentation lock.
        if was_active:
            self.speaker.stop()
        session = getattr(plan, "lesson_session", None) if plan else None
        if session:
            self._active_lesson = session
            session.command("play", session.snapshot()["epoch"])
            return True
        if not plan:
            self._restore_annotation_visibility()
            if self.speaker.say(answer):
                self._mark_reply_metric("audio")
            return True
        segments = plan.segments
        with self._visual_annotations_lock:
            state = getattr(self._visual_turn, "annotation_state", None)
            if state is None or state is not self._visual_annotations:
                state = {}
            self._speech_sync_state = state or None
            items = state.get("items", [])
            linked = {index for _, indices, _ in segments for index in indices}
            visible = set(range(len(items))) - linked
            if linked or "visible_indices" in state:
                state["visible_indices"] = sorted(visible)
                state["revision"] += 1
                state["expires_at"] = time.monotonic() + (
                    120 if linked else state.get("duration_ms", 12000) / 1000)

        def advance(index):
            if linked:
                # Recheck the target before displaying each new mark.
                self.current_visual_annotations()
            with self._speech_sync_lock:
                if self._speech_sync is not plan or not plan.advance(index):
                    return
                piece, indices, _ = segments[index]
                with self._visual_annotations_lock:
                    if self._visual_annotations is state and linked:
                        visible.update(indices)
                        state["visible_indices"] = sorted(visible)
                        state["active_index"] = indices[0] if indices else None
                        state["segment"] = piece
                        state["revision"] += 1
                        state["expires_at"] = time.monotonic() + 120
                        self.bus.push({"type": "explanation_segment", "text": piece,
                                       "active_index": state["active_index"]})

        def finish(index, success):
            if success and index != len(segments) - 1:
                return
            with self._speech_sync_lock:
                if self._speech_sync is not plan or not plan.finish():
                    return
                with self._visual_annotations_lock:
                    if self._visual_annotations is state and linked:
                        state["visible_indices"] = list(range(len(items)))
                        state["active_index"] = None
                        state["segment"] = ""
                        state["revision"] += 1
                        state["expires_at"] = time.monotonic() + state.get("duration_ms", 12000) / 1000

        if segments and self.speaker.say_segments([p for p, _, _ in segments], advance, finish):
            self._mark_reply_metric("audio")
            return True
        finish(-1, False)
        return True

    def _restore_annotation_visibility(self):
        with self._visual_annotations_lock:
            state = getattr(self._visual_turn, "annotation_state", None)
            if state is self._visual_annotations and "visible_indices" in state:
                state["visible_indices"] = list(range(len(state.get("items", []))))
                state["active_index"] = None
                state["segment"] = ""
                state["revision"] += 1
                state["expires_at"] = time.monotonic() + state.get("duration_ms", 12000) / 1000

    def card_speech_progress(self, card_id):
        with self._paper_lock:
            plan = getattr(self, "_card_speech", {}).get(card_id)
        return plan.snapshot() if plan else None

    def discard_paper_card(self, card_id):
        card = visual_notes.get_card(card_id)
        if card:
            self.bus.push({"type": "card_invalidated", "card_id": card_id, "revision": card["revision"]})
        visual_notes.discard_card(card_id)
        self._ensure_speech_sync()
        with self._speech_schedule_lock:
            session = getattr(self, "_active_lesson", None)
            if session and session.card_id == card_id:
                self._close_active_lesson()
        with self._paper_lock:
            getattr(self, "_card_speech", {}).pop(card_id, None)
            cards = getattr(self, "_response_cards", {})
            for response_id, existing in list(cards.items()):
                if existing == card_id:
                    del cards[response_id]

    def cancel_speech_presentation(self):
        self._ensure_speech_sync()
        with self._speech_schedule_lock:
            self._speech_turn_id += 1
            self._stream_speech_owner = None
            self._stream_speech_ticket = None
            self._close_active_lesson()
            with self._speech_sync_lock:
                plan = self._speech_sync
                self._speech_sync = None
                if plan:
                    plan.cancel()
                self._speech_sync_state = None
                self.clear_visual_annotations()
            self.speaker.stop()

    def clear_visual_annotations(self) -> None:
        with self._visual_annotations_lock:
            revision = int(self._visual_annotations.get("revision", 0)) + 1
            self._visual_annotations = {
                "schema_version": VISUAL_SCHEMA_VERSION, "revision": revision,
                "turn_id": getattr(self, "_speech_turn_id", 0),
                "items": [], "expires_at": 0.0,
            }

    def _set_selection_prompt(self, prompt, turn_id, cancel_event):
        # A delayed answer may never replace the current turn's overlay.
        with self._speech_schedule_lock:
            if turn_id != self._speech_turn_id or (cancel_event and cancel_event.is_set()):
                return
            with self._visual_annotations_lock:
                revision = int(self._visual_annotations.get("revision", 0)) + 1
                self._visual_annotations = {
                    "schema_version": VISUAL_SCHEMA_VERSION, "revision": revision,
                    "turn_id": turn_id, "items": [], "selection_prompt": prompt[:1000],
                    "expires_at": time.monotonic() + 30,
                }

    def current_visual_annotations(self) -> dict:
        with self._visual_annotations_lock:
            tracked = self._visual_annotations
            if (tracked.get("frame_info") and
                    not (self.cfg.get("companion_live_view_consent")
                         and self.cfg.get("screen_context_consent"))):
                self._visual_annotations = {
                    "schema_version": VISUAL_SCHEMA_VERSION,
                    "revision": int(tracked.get("revision", 0)) + 1,
                    "items": [], "expires_at": 0.0,
                }
                tracked = self._visual_annotations
            info = tracked.get("frame_info")
            if info:
                selection = tracked.get("selection")
                if selection:
                    window = tuple(selection.get("window") or ())
                    window = window if actions.selected_region_is_owned(window, selection.get("region")) else None
                    display = actions.selected_window_primary_display(window) if window else None
                else:
                    window, display = actions.foreground_window_identity(), actions.foreground_primary_display()
                # Polling can check window identity without acquiring pixels.
                if (not window or list(window) != info.get("window") or not display
                        or display[0] != info.get("display") or list(display[1]) != info.get("bounds")
                        or (tracked.get("cancel_event") and tracked["cancel_event"].is_set())
                        or (tracked.get("viewport") is not None
                            and viewport_guard.stamp(window) != tracked["viewport"])):
                    self._visual_annotations = {
                        "schema_version": VISUAL_SCHEMA_VERSION,
                        "revision": int(tracked.get("revision", 0)) + 1,
                        "items": [], "expires_at": 0.0, "invalidated": True,
                    }
        with self._visual_annotations_lock:
            current = self._visual_annotations
            if (current.get("items") or current.get("anchor") or current.get("selection_prompt")) and current.get("expires_at", 0.0) <= time.monotonic():
                revision = int(current.get("revision", 0)) + 1
                self._visual_annotations = {
                    "schema_version": VISUAL_SCHEMA_VERSION, "revision": revision,
                    "items": [], "expires_at": 0.0,
                }
                current = self._visual_annotations
            return {
                "schema_version": int(current.get("schema_version", 0)),
                "revision": int(current.get("revision", 0)),
                "turn_id": current.get("turn_id", getattr(self, "_speech_turn_id", 0)),
                "selection_prompt": current.get("selection_prompt", ""),
                "items": list(current.get("items", [])),
                "duration_ms": int(current.get("duration_ms", 0)),
                "active_index": current.get("active_index"),
                "visible_indices": current.get("visible_indices"),
                "segment": current.get("segment", ""),
                "invalidated": bool(current.get("invalidated")),
                "frame": current.get("frame_info"),
            }

    # -- events ---------------------------------------------------------- #
    def push(self, event: dict) -> None:
        self.bus.push(event)

    def push_state(self, state: str, detail: str = "") -> None:
        self.state = state
        self.bus.push({"type": "state", "value": state, "detail": detail})

    def _on_brain_event(self, event: dict) -> None:
        if event.get("type") == "state":
            self.state = str(event.get("value") or "idle")
        if event.get("type") == "screen_frame_transfer":
            self._screen_frame_transfer = {
                "active": bool(event.get("active")),
                "remote": bool(event.get("remote")),
            }
        if event.get("type") == "math_lesson":
            lesson = math_teaching.validate_lesson(event.get("lesson"))
            if lesson:
                self._visual_turn.card_items = _math_card_items(lesson)
            return
        if event.get("type") == "visual_annotations":
            event = dict(event)
            anchor = event.pop("_local_anchor", None)
            viewport = event.pop("_viewport", None)
            frame_info = event.pop("_frame_info", None)
            signature = event.pop("_frame_signature", None)
            selection = event.pop("_selection", None)
            cancel_event = event.pop("_cancel_event", None)
            if cancel_event is not None and cancel_event.is_set():
                return
            items = event.get("items")
            if isinstance(items, list):
                clean = [{k: v for k, v in item.items() if k != "explanation"} for item in items]
                self._ensure_speech_sync()
                with self._speech_schedule_lock:
                    turn_id = getattr(self._visual_turn, "speech_turn_id", None)
                    if turn_id is not None and turn_id != self._speech_turn_id:
                        return
                    self._visual_turn.links = [(item.get("explanation", ""), index)
                                               for index, item in enumerate(items) if item.get("explanation")]
                    self._visual_turn.card_items = [item for item in clean
                                                    if item.get("kind") in {"equation", "graph", "geometry"}]
                    self._visual_turn.annotation_state = self.set_visual_annotations(
                        clean, event.get("duration_ms", 12000), anchor,
                        frame_info, signature, cancel_event, selection, viewport,
                        hidden_indices={index for _, index in self._visual_turn.links})
        self.bus.push(event)

    def _start_wake_word(self) -> None:
        if self._no_voice or not self.cfg.get("wake_word", False):
            return
        access_key = self.cfg.get("wake_word_access_key", "")
        mic_index = self.cfg.get("mic_index")
        ok = self.wake_word.start(access_key=access_key, mic_index=mic_index)
        if not ok:
            print("[WakeWord] Could not start (pvporcupine not installed or no access key)")

    def _on_wake_word(self) -> None:
        """Called when wake word is detected."""
        if self._closing or self._listen_lock.locked():
            return
        print("[WakeWord] Triggered -> opening tiny window and starting listen")

        # Open tiny window near cursor via shell control endpoint.
        try:
            import shell
            shell.request("companion")
        except Exception as e:
            print(f"[WakeWord] Failed to open tiny window: {e}")

        # Start listening
        self.listen_async("wake_word")

    def _stop_wake_word(self) -> None:
        try:
            self.wake_word.stop()
        except Exception:
            pass

    def _on_speak_start(self) -> None:
        self._speaking = True
        self._cloud_voice_active = bool(self.speaker.cloud_consent)
        self.push_state("speaking")
        self.bus.push({"type": "cloud_voice", "active": self._cloud_voice_active,
                       "mode": "speak" if self._cloud_voice_active else "speak-local"})

    def _on_speak_end(self) -> None:
        self._speaking = False
        self._speech_level = None
        self._cloud_voice_active = False
        self.bus.push({"type": "cloud_voice", "active": False})
        if not self._listening:
            self.push_state("idle")

    def _on_speak_error(self, message: str) -> None:
        self._speech_error = message
        self._speech_error_until = time.monotonic() + 15.0
        self.bus.push({"type": "error", "kind": "speech", "text": message})

    def _on_speak_level(self, level: Optional[float]) -> None:
        self._speech_level = level

    def _speak(self, text: str) -> None:
        self.speaker.say(text)

    # -- conversation ---------------------------------------------------- #
    def reply(self, user_text: str, source: str = "chat",
              cancel_event: Optional[threading.Event] = None) -> str:
        cancel_event = cancel_event if cancel_event is not None else threading.Event()
        with self._turns_lock:
            if cancel_event.is_set():
                return ""
            self._active_turns.add(cancel_event)
        selection = (self.scribble.claim()
                     if source == "companion" and
                     (selection_applies(user_text) or
                      (selection_allowed(user_text) and self.scribble.has_selection())) else None)
        metrics = getattr(self, "metrics", None)
        visual_turn = getattr(self, "_visual_turn", None)
        turn = metrics.begin() if metrics and visual_turn else None
        previous_turn = getattr(visual_turn, "metric_turn", None)
        if visual_turn:
            visual_turn.metric_turn = turn
        try:
            return self._reply_turn(user_text, source, cancel_event, selection)
        finally:
            if turn is not None and not cancel_event.is_set():
                metrics.mark(turn, "done", time.monotonic_ns() // 1_000_000)
            if visual_turn:
                visual_turn.metric_turn = previous_turn
            self.scribble.finish(selection)
            with self._turns_lock:
                self._active_turns.discard(cancel_event)
                if hasattr(self, "_active_streams"):
                    self._active_streams.pop(cancel_event, None)

    def _mark_reply_metric(self, stage):
        turn = getattr(getattr(self, "_visual_turn", None), "metric_turn", None)
        metrics = getattr(self, "metrics", None)
        if turn is not None and metrics:
            metrics.mark(turn, stage, time.monotonic_ns() // 1_000_000)

    def present_card(self, title: str, body: str, items=None, strokes=None, note_id="", *, thread=None,
                     response_id=None, turn=None) -> bool:
        """Open a transient native card. Its data stays in memory until explicitly saved."""
        if thread and thread != getattr(getattr(self, "history", None), "current", None):
            return False
        card = visual_notes.create_card(title, body, items, strokes, note_id, thread=thread,
                                         response_id=response_id, turn=turn)
        plan = getattr(getattr(self, "_visual_turn", None), "speech_plan", None)
        if plan and items:
            with self._paper_lock:
                if not hasattr(self, "_card_speech"):
                    self._card_speech = {}
                self._card_speech[card["id"]] = plan
                session = getattr(plan, "lesson_session", None)
                if session:
                    session.card_id = card["id"]
                while len(self._card_speech) > 128:
                    del self._card_speech[next(iter(self._card_speech))]
        if desktop_shell.request("card-open-" + card["id"]):
            if response_id:
                with self._paper_lock:
                    if not hasattr(self, "_response_cards"):
                        self._response_cards = {}
                    self._response_cards[response_id] = card["id"]
                    while len(self._response_cards) > 128:
                        del self._response_cards[next(iter(self._response_cards))]
            audit.log("Opened a desktop paper card", source="notes")
            return True
        visual_notes.discard_card(card["id"])
        with self._paper_lock:
            getattr(self, "_card_speech", {}).pop(card["id"], None)
        return False

    def resolve_live_card(self, thread, card_id, revision):
        """Resolve a revision only while its conversation is selected."""
        with self.history._lock:
            if not thread or thread != self.history.current:
                return None
            return history.resolve_card(thread, card_id, revision)

    def open_response_card(self, response_id, *, card_id=None, revision=None):
        """Reuse a live card for this chat, or create one from the retained answer."""
        with getattr(self, "_recall_lock", nullcontext()):
            return self._open_response_card(response_id, card_id=card_id, revision=revision)

    def _open_response_card(self, response_id, *, card_id=None, revision=None):
        with self._paper_lock:
            response = self._paper_answers.get(response_id) if isinstance(response_id, str) else None
            existing_id = getattr(self, "_response_cards", {}).get(response_id) if response else None
        if not response or not response[0] or response[0] != self.history.current:
            return None
        thread, answer = response
        if card_id is not None or revision is not None:
            with self._recall_lock, self.history._lock:
                card = self.resolve_live_card(thread, card_id, revision)
                if not card or card.get("response_id") != response_id:
                    return None
                opened = bool(desktop_shell.request("card-open-" + card["id"]))
                if opened:
                    audit.log("Opened a desktop paper card", source="notes")
                return opened
        card_id = existing_id
        card = visual_notes.get_card(card_id) if card_id else None
        if card and card.get("retired"):
            return None
        if card and card.get("thread") == thread:
            if desktop_shell.request("card-open-" + card_id):
                audit.log("Opened a desktop paper card", source="notes")
                return True
            return False
        return self.present_card(**answer, thread=thread, response_id=response_id)

    def _latest_paper_response_id(self, answer):
        """Find the retained response for a latest-answer card while holding the paper lock."""
        return next((ident for ident, (_, value) in self._paper_answers.items() if value is answer), None)

    def recalled_visual_note(self, thread):
        """Resolve only a live saved note in the currently selected chat."""
        with self._recall_lock, self.history._lock:
            if not thread or thread != self.history.current:
                return None
            # Resolve the ID before loading note content, then check its existence.
            chat = self.history.get(thread)
            note_id = chat.get("recall_note") if chat else None
            if not self.history.recalled_note(thread, {note_id} if note_id else set()):
                return None
            note = visual_notes.get_note(note_id)
            if not note:
                self.history.forget_note(note_id)
            return note

    def save_visual_note(self, body):
        """Save a note and optionally link a user-reviewed card to its own chat."""
        with self._recall_lock, self.history._lock:
            remember = body.get("remember_lesson") is True
            card = visual_notes.get_card(body.get("card_id"))
            if remember:
                if (not self.history.recall_enabled or not card or card.get("retired") or not card.get("thread")
                        or card["thread"] != self.history.current
                        or (card.get("note_id") or "") != (body.get("id") or "")):
                    raise ValueError("This card cannot be linked to the current chat.")
            note = visual_notes.save_note(
                str(body.get("id", "")), body.get("title", ""), body.get("strokes"),
                body.get("visual_items"), body.get("body"),
            )
            if body.get("id"):
                self._invalidate_note_cards(note["id"])
            if card:
                visual_notes.bind_card_note(card["id"], body.get("id") or "", note["id"])
                response_id = card.get("response_id")
                if response_id and card.get("note_id") == note["id"] and not card.get("retired"):
                    with self._paper_lock:
                        if response_id in self._paper_answers:
                            links = getattr(self, "_paper_note_links", None)
                            if links is None:
                                self._paper_note_links = links = {}
                            links.setdefault(response_id, set()).add(note["id"])
            if remember:
                try:
                    note["lesson_linked"] = self.history.remember_note(card["thread"], note["id"])
                except OSError:
                    note["lesson_linked"] = False
                if note["lesson_linked"]:
                    self._saved_note_suggestion(card, note["id"])
            return note

    def delete_visual_note(self, note_id):
        with self._recall_lock:
            removed = visual_notes.delete_note(note_id)
            if removed:
                self._invalidate_note_cards(note_id)
                self.history.forget_note(note_id)
            return removed

    def _invalidate_note_cards(self, note_id):
        links = getattr(self, "_paper_note_links", {})
        responses = set()
        if links:
            with self._paper_lock:
                responses.update(response_id for response_id, notes in links.items() if note_id in notes)
        with getattr(self, "_speech_schedule_lock", nullcontext()):
            invalidated = visual_notes.invalidate_note_cards(note_id, responses)
            session = getattr(self, "_active_lesson", None)
            if session and any(item["card_id"] == session.card_id for item in invalidated):
                self._close_active_lesson()
        for item in invalidated:
            card = visual_notes.get_card(item["card_id"])
            response_id = card.get("response_id") if card else None
            if response_id:
                responses.add(response_id)
            self.bus.push({"type": "card_invalidated", **item})
        if not responses:
            return
        with self._paper_lock:
            for response_id in responses:
                answer = self._paper_answers.pop(response_id, None)
                self._response_cards.pop(response_id, None)
                links.pop(response_id, None)
                if answer and answer[1] is self._paper_answer:
                    self._paper_answer, self._paper_thread = None, None

    def _suggestion_card(self, response_id, thread):
        with self._paper_lock:
            card_id = getattr(self, "_response_cards", {}).get(response_id)
        card = visual_notes.get_card(card_id)
        if not card or not history.resolve_card(thread, card_id, card["revision"]):
            return None
        return {"card_id": card_id, "revision": card["revision"]}

    def _suggestion_busy(self):
        brain = self.brain
        return (getattr(brain, "pending", None) is not None
                    or getattr(brain, "_model_proposal", None) is not None
                    or getattr(brain, "_focus_pending", None) is not None
                    or getattr(self, "_dictating", False)
                    or getattr(getattr(self, "ui_action_drafts", None), "_draft", None) is not None
                    or (getattr(self, "file_review_drafts", None) is not None
                        and self.file_review_drafts.has_pending())
                    or (getattr(self, "desktop_actions", None) is not None
                        and self.desktop_actions.has_pending())
                    or (getattr(self, "desktop_plan_drafts", None) is not None
                        and self.desktop_plan_drafts.has_pending())
                    or (getattr(self, "desktop_tasks", None) is not None
                        and self.desktop_tasks.status()["state"] in {"running", "stopping"}))

    def _saved_note_suggestion(self, card, note_id):
        """Offer only the explicitly linked lesson from the current response."""
        if (not card or not card.get("response_id") or type(card.get("turn")) is not int
                or not any(item.get("kind") == "math_lesson" for item in card.get("visual_items", []))):
            return
        with self._speech_schedule_lock:
            response = self._paper_answers.get(card["response_id"])
            if (card.get("thread") != self.history.current or not response
                    or response[0] != card["thread"] or not self.history.recall_enabled):
                return
            target = self._suggestion_card(card["response_id"], card["thread"])
            if not target or target["card_id"] != card["id"]:
                return
            if self._suggestions.reserve_save(self.cfg.get("suggest_next") is True,
                                               card["turn"], self._suggestion_busy()):
                self.bus.push({"type": "suggestion", "turn": card["turn"], "thread": card["thread"],
                               "kind": "saved_note", "response_id": card["response_id"], "note_id": note_id,
                               **target})

    def _suggestion_completed(self, thread, turn, response_id, kind, cancel_event, speech_turn=None):
        """Publish an optional action only for the still-current completed turn."""
        if (not thread or not response_id or kind != "lesson"
                or getattr(self, "cfg", {}).get("suggest_next") is not True):
            return
        with self._speech_schedule_lock:
            if ((cancel_event and cancel_event.is_set())
                    or (speech_turn is not None and speech_turn != self._speech_turn_id)
                    or thread != self.history.current):
                return
            busy = self._suggestion_busy()
            target = self._suggestion_card(response_id, thread)
            if not target:
                return
            if self._suggestions.reserve(self.cfg.get("suggest_next") is True, turn, busy):
                self.bus.push({"type": "suggestion", "turn": turn, "thread": thread,
                               "kind": kind, "response_id": response_id, **target})

    def _reply_turn(self, user_text: str, source: str, cancel_event: threading.Event, selection=None) -> str:
        if cancel_event and cancel_event.is_set():
            return ""
        suggestions = getattr(self, "_suggestions", None)
        suggestion_turn = suggestions.begin() if suggestions else None
        # A real history store creates a chat on first use. In partial callers
        # without a known identity, ordinary replies still work and recall is off.
        store = getattr(self, "history", None)
        thread = store.current_chat()["id"] if isinstance(store, history.History) else getattr(store, "current", None)
        thread = thread if isinstance(thread, str) and thread else None
        thread_args = {"thread": thread} if thread else {}
        followup = self._lesson_followup(user_text) if source in {"chat", "companion"} else None
        controlled = (self._lesson_text_control(user_text)
                      if not followup and source in {"chat", "companion"} else None)
        recall, clarification = (self._recall_request(user_text, thread)
                                 if thread and not followup and not controlled and source in {"chat", "companion"}
                                 else ([], None))
        if recall or clarification:
            audit.log("Revisited a lesson", source="notes")
        if followup or controlled or clarification:
            result = followup or controlled or clarification
            for role, text in (("user", user_text), ("assistant", result)):
                if role == "assistant" and text:
                    self._mark_reply_metric("text")
                self.bus.push({"type": "message", "role": role, "text": text,
                               "turn": suggestion_turn, "thread": thread})
                self.history.append(role, text, **thread_args)
            self.bus.push({"type": "history", "chats": self.history.list_chats()})
            if (followup or clarification) and (not cancel_event or not cancel_event.is_set()):
                if self.speaker.say(result):
                    self._mark_reply_metric("audio")
            return result
        # Local math and other server-side routes can bypass Brain.handle.
        # An unrelated turn must also invalidate a pending screen choice.
        if not focus_question.choice_number(user_text):
            self.brain.clear_focus_question()
        self._visual_turn.speech_turn_id = self._begin_speech_turn()
        self._visual_turn.links = []
        self._visual_turn.card_items = []
        self._visual_turn.speech_plan = None
        self._visual_turn.annotation_state = None
        self.bus.push({"type": "message", "role": "user", "text": user_text,
                       "turn": suggestion_turn, "thread": thread})
        self.history.append("user", user_text, **thread_args)
        self.push_state("thinking")
        paper_request = None
        recallable = False
        stream_turn = uuid.uuid4().hex
        stream_seq = 0
        stream_pending = ""
        stream_timer = None
        stream_lock = threading.RLock()
        stream_closed = False
        speech_turn = self._visual_turn.speech_turn_id
        sentence_queue = SentenceQueue()
        spoken_text = ""
        speech_queued = False
        early_speech = source == "chat" and is_plain_information_request(user_text)

        def flush_stream():
            nonlocal stream_seq, stream_pending, stream_timer
            with stream_lock:
                if stream_timer:
                    stream_timer.cancel()
                    stream_timer = None
                if (stream_closed or not stream_pending or (cancel_event and cancel_event.is_set())
                        or (thread and self.history.current != thread)):
                    return
                # Serialize publication with stop so no chunk can follow its cancel event.
                with getattr(self, "_turns_lock", None) or nullcontext():
                    if cancel_event and cancel_event.is_set():
                        return
                    if hasattr(self, "_active_streams"):
                        self._active_streams[cancel_event] = stream_turn
                    stream_seq += 1
                    self._mark_reply_metric("text")
                    self.bus.push({"type": "stream_text", "turn": stream_turn, "seq": stream_seq,
                                   "text": stream_pending, "thread": thread})
                stream_pending = ""

        def stream_piece(piece):
            nonlocal stream_pending, stream_timer, spoken_text, speech_queued
            with stream_lock:
                if stream_closed or (cancel_event and cancel_event.is_set()) or (thread and self.history.current != thread):
                    return
                spoken_text += piece
                for sentence in sentence_queue.feed(speech_turn, piece, False):
                    if early_speech and self._queue_stream_sentence(speech_turn, sentence, cancel_event):
                        speech_queued = True
                stream_pending += piece
                if not stream_seq:
                    flush_stream()
                elif stream_timer is None:
                    stream_timer = threading.Timer(0.05, flush_stream)
                    stream_timer.daemon = True
                    stream_timer.start()

        try:
            selection_args = {"selection": selection} if selection else {}
            if (source == "companion" and selection_applies(user_text) and not selection
                    and (scribble.refers_to_selection(user_text)
                         or re.search(r"^\s*bu\s+(?:ne|nedir|neden|nasıl)\b", user_text, re.I))):
                selection_args = {"selection": {"status": "invalid"}}
            graph_dimension = graph_mode(user_text) if source in {"companion", "chat"} else None
            local_math = (source in {"companion", "chat"} and not recall and not selection_args
                          and not current_screen_request(user_text))
            geometry = geometry_steps.solve_lesson(user_text) if local_math else None
            paper_request = re.fullmatch(
                r"\s*(?:show (?:that|this|your (?:last|previous) answer) (?:on (?:a |the )?(?:paper|card)|as (?:a )?(?:paper|card))"
                r"|(?:make|create|show) (?:a |the )?(?:paper card|note card)(?: (?:from|of) (?:that|this|your last answer))?"
                r"|(?:bunu|son yanıtını) (?:kâğıda|kağıda|nota) (?:yaz|dök))\s*[.!?]*\s*", user_text, re.I)
            if selection:
                # A fresh, explicitly drawn region is the context for this
                # turn, including requests that also mention graphs or 3D.
                # Never route such requests to text-only drawing generators.
                answer = self.brain.handle(
                    user_text, allow_screen_capture=True, source=source,
                    cancel_event=cancel_event, **selection_args, **thread_args)
                # Only use the image-grounded answer as descriptive input.
                # Never run model-generated instructions or capture a second frame.
                selected_mode = drawing_mode(user_text)
                selection_valid = selection.get("valid", lambda: False)
                if (selection.get("status") == "selected" and selected_mode in {"2d", "3d"}
                        and isinstance(answer, str) and answer.strip()
                        and not answer.lower().startswith(("i could not", "i can't", "i cannot",
                                                           "screen request cancelled", "the selected",
                                                           "the screen or target"))
                        and not _unsafe_visual_input(answer) and selection_valid()
                        and not cancel_event.is_set()):
                    prompt = ("Draw a 3D model of " if selected_mode == "3d" else "Draw a 2D diagram of ")
                    prompt += answer[:700]
                    generator = generate_paper_scene if selected_mode == "3d" else generate_paper_diagram
                    _, visual_items = generator(self.brain.llm, prompt, cancel_event)
                    if selection_valid() and not cancel_event.is_set():
                        self._visual_turn.card_items = visual_items
                        if not visual_items:
                            answer += "\nI could not create a reliable drawing of the selected area."
            elif recall:
                answer = self.brain.handle(user_text, allow_screen_capture=False, source=source,
                                           cancel_event=cancel_event, lesson_context=recall, **thread_args)
            elif paper_request:
                with getattr(self, "_recall_lock", nullcontext()):
                    with self._paper_lock:
                        previous = self._paper_answer if self._paper_thread == thread else None
                        previous_id = self._latest_paper_response_id(previous) if previous else None
                    if not previous:
                        answer = "There is no recent answer to put on paper yet."
                    else:
                        try:
                            opened = self.present_card(**previous, thread=thread, response_id=previous_id)
                        except ValueError:
                            opened = False
                        answer = "Opened the paper card." if opened else "I could not open the paper card."
            elif geometry:
                lesson, item = geometry
                lesson = teaching_profile.present(lesson, getattr(self, "cfg", {}).get("teaching_v1"))
                answer = math_teaching.lesson_text(lesson)
                self._visual_turn.card_items = [item, lesson]
                recallable = True
            elif source in {"companion", "chat"} and drawing_mode(user_text) == "invalid":
                answer = "Please describe the subject in words without including code, links or file paths."
            elif graph_dimension == "3d":
                answer = "A 3D graph is not supported yet. I can draw a 2D graph if you provide a function of x."
            elif graph_dimension == "2d":
                answer, graphs = generate_paper_graph(self.brain.llm, user_text, cancel_event)
                self._visual_turn.card_items = graphs
                recallable = True
            elif source in {"companion", "chat"} and drawing_mode(user_text) == "3d":
                answer, scenes = generate_paper_scene(self.brain.llm, user_text, cancel_event)
                self._visual_turn.card_items = scenes
                recallable = True
            elif source in {"companion", "chat"} and drawing_mode(user_text) == "2d":
                answer, diagrams = generate_paper_diagram(self.brain.llm, user_text, cancel_event)
                self._visual_turn.card_items = diagrams
                recallable = True
            elif local_math and (lesson := math_teaching.solve_request(user_text)):
                lesson = teaching_profile.present(lesson, getattr(self, "cfg", {}).get("teaching_v1"))
                answer = math_teaching.lesson_text(lesson)
                self._visual_turn.card_items = _math_card_items(lesson)
                recallable = True
            elif local_math and math_teaching.is_math_attempt(user_text):
                answer = ("Please send one complete arithmetic expression or linear or quadratic "
                          "equation in x. I could not solve this input safely.")
            else:
                answer = self.brain.handle(
                    user_text,
                    allow_screen_capture=source in {"chat", "companion"},
                    source=source,
                    cancel_event=cancel_event,
                    **selection_args,
                    **({"stream_callback": stream_piece} if source == "chat" and not recall else {}),
                    **({"lesson_context": recall} if recall else {}),
                    **thread_args,
                )
        except Exception:
            traceback.print_exc()
            answer = "Something went wrong on my side, but I'm still here."
        with stream_lock:
            flush_stream()
            stream_closed = True
        if (cancel_event and cancel_event.is_set()) or (thread and self.history.current != thread):
            sentence_queue.cancel(speech_turn)
            self._cancel_stream_speech(speech_turn)
            if stream_seq:
                self.bus.push({"type": "stream_cancel", "turn": stream_turn, "thread": thread})
            return ""
        if (source == "companion" and isinstance(answer, str)
                and answer.startswith("I found multiple questions. Choose one by number:")):
            self._set_selection_prompt(answer, self._visual_turn.speech_turn_id, cancel_event)
        links = list(self._visual_turn.links)
        card_items = list(self._visual_turn.card_items)
        has_scene = any(item.get("kind") in {"scene2d", "scene3d"} for item in card_items)
        lesson = next((item for item in card_items if item.get("kind") == "math_lesson"), None)
        segments = (_math_segments(lesson) if lesson else
                    _explanation_segments(answer, links) if links or has_scene else [])
        if has_scene and not lesson:
            segments = speech_sync.split_scene_segments(segments, card_items)
        plan = (speech_sync.SpeechPresentation(segments, card_items, cancel_event)
                if segments and (links or has_scene or lesson) else None)
        if plan and lesson:
            plan.lesson_session = self._make_lesson_session(plan, lesson)
            plan.lesson_session.thread = thread
        self._visual_turn.speech_plan = plan
        response_id = None
        if not paper_request:
            card_items = list(getattr(self._visual_turn, "card_items", []))
            if isinstance(answer, str) and answer.strip():
                with self._paper_lock:
                    self._paper_answer = {"title": "Math notebook" if lesson else "Helpie answer",
                                          "body": "" if lesson else answer[:8000], "items": card_items}
                    self._paper_thread = thread
                    response_id = uuid.uuid4().hex
                    self._paper_answers[response_id] = (thread, self._paper_answer)
                    if len(self._paper_answers) > 128:
                        expired = next(iter(self._paper_answers))
                        del self._paper_answers[expired]
                        getattr(self, "_paper_note_links", {}).pop(expired, None)
            # A note dictated or typed to the companion also gets its own paper.
            note = re.fullmatch(r"\s*(?:take a note|make a note|note that|add a note|not al)[:\s]+(.+)",
                                user_text, re.I | re.S)
            if source == "companion" and note and answer == "Saved to your notes.":
                try:
                    self.present_card("Note", note.group(1).strip()[:8000], thread=thread)
                except ValueError:
                    pass
            elif (source == "companion" and selection and selection.get("status") == "selected"
                  and answer and not answer.startswith(("I could not", "Screen request cancelled",
                                                         "The screen or target changed",
                                                         "Something went wrong"))):
                try:
                    opened = self.present_card("Helpie visual answer", "" if lesson else answer[:8000],
                                               card_items, thread=thread, response_id=response_id,
                                               turn=suggestion_turn if lesson else None)
                except ValueError:
                    opened = False
                if not opened:
                    answer += "\nI could not open the desktop note. Please try again."
            elif (source in {"companion", "chat"} and card_items and (
                    any(item.get("kind") in {"scene2d", "scene3d", "graph", "math_lesson"} for item in card_items)
                    or (source == "companion" and (standalone_graph_request(user_text) or re.search(
                    r"\b(?:draw|plot|generate|create|make)\b.*\b(?:graph|equation|formula|geometry|diagram)\b"
                    r"|\b(?:grafik|denklem|geometri|formül)\w*.*\b(?:çiz|oluştur|yaz)\b", user_text, re.I))))):
                try:
                    self.present_card("Math notebook" if lesson else "Helpie visual answer",
                                      "" if lesson else answer[:8000], card_items, thread=thread,
                                      response_id=response_id, turn=suggestion_turn if lesson else None)
                except ValueError:
                    pass
        if answer:
            self._mark_reply_metric("text")
        self.bus.push({"type": "message", "role": "assistant", "text": answer, "response_id": response_id,
                       "turn": suggestion_turn, "thread": thread,
                       **({"stream_turn": stream_turn} if stream_seq else {})})
        lesson_meta = None
        if recallable and card_items and response_id:
            title = lesson.get("expression", "") if lesson else user_text
            lesson_meta = {"id": response_id, "title": title or "Lesson"}
        self.history.append("assistant", answer, **({"lesson": lesson_meta, **thread_args} if thread else {}))
        self.bus.push({"type": "history", "chats": self.history.list_chats()})
        if source in {"chat", "companion"} and lesson and response_id:
            self._suggestion_completed(thread, suggestion_turn, response_id, "lesson", cancel_event,
                                       self._visual_turn.speech_turn_id)
        # A replaced response (such as an action proposal) must not replay
        # the streamed text as a second answer.
        streamed_speech = False
        tail = (speech_sync.finish_text_stream(sentence_queue, speech_turn, spoken_text, answer, bool(plan))
                if speech_queued else None)
        if speech_queued and tail is not None:
            for sentence in tail:
                self._queue_stream_sentence(speech_turn, sentence, cancel_event)
            streamed_speech = True
        elif speech_queued:
            self._cancel_stream_speech(speech_turn)
        if streamed_speech:
            return answer
        if cancel_event:
            with self._voice_turn_guard:
                if not cancel_event.is_set():
                    self._schedule_explanation(answer, links, cancel_event, plan)
        else:
            self._schedule_explanation(answer, links, cancel_event, plan)
        return answer

    def _on_reminder(self, item: dict) -> None:
        text = str(item.get("text") or "Reminder")
        line = f"Reminder: {text}"
        self.bus.push({"type": "message", "role": "assistant", "text": line})
        self.history.append("assistant", line)
        self.bus.push({"type": "reminders", "reminders": self.reminders.list()})
        self.speaker.say(line)

    def listen(self, reason: str = "manual", cancel_event: Optional[threading.Event] = None) -> None:
        push_to_talk = reason == "push_to_talk"
        if cancel_event and cancel_event.is_set():
            return
        if self._no_voice:
            if push_to_talk:
                self._push_to_talk_stop.set()
            self.push_state("idle")
            self.bus.push({"type": "error", "text": "Voice input is disabled in this run."})
            return
        multilingual = self.cfg.get("language") == "groq-auto"
        consent = "groq_speech_consent" if multilingual else "cloud_speech_consent"
        if not self.cfg.get(consent, False) or (multilingual and not self.cfg.get("groq_speech_key")):
            if push_to_talk:
                self._push_to_talk_stop.set()
            self.push_state("idle")
            self.bus.push({
                "type": "error",
                "text": ("Enable Groq transcription and save a Groq speech key in Settings → Voice."
                         if multilingual else "Enable Google transcription in Settings → Voice. Typed commands still work."),
            })
            return
        if not self._listen_lock.acquire(blocking=False):
            if push_to_talk:
                self._push_to_talk_stop.set()
            return
        try:
            self._listening = True
            self._dictating = reason == "dictation"
            target = None
            if reason == "dictation":
                try:
                    target = self.brain.dictation.capture()
                except Exception:
                    self.push_state("idle")
                    self.bus.push({"type": "error", "text": "Focus a supported editable text field to dictate."})
                    return
            self._turn = 0
            while not self._closing:
                self.push_state("listening")
                started = time.time()
                loudest = 0.0
                last_push = 0.0

                def on_level(value: float) -> None:
                    nonlocal last_push, loudest
                    self._voice_level = max(0.0, min(1.0, value))
                    loudest = max(loudest, value)
                    now = time.time()
                    if now - last_push > 0.08:
                        last_push = now
                        self.bus.push({"type": "level", "value": round(value, 3)})

                wav = self.listener.listen(
                    mic_index=self.cfg.get("mic_index"),
                    phrase_limit=60.0 if push_to_talk else 14.0,
                    stop_event=self._push_to_talk_stop if push_to_talk else None,
                    cancel_event=cancel_event,
                    on_level=on_level,
                    on_speech=lambda: self.push_state("hearing"),
                )
                if self._closing or (cancel_event and cancel_event.is_set()):
                    break

                if not wav:
                    if loudest < 0.02 and time.time() - started > 3:
                        self.bus.push({"type": "hint", "text":
                                       "No sound reached the microphone. Check that it is on and unmuted."})
                    self.push_state("idle")
                    break

                # A permission or provider change during recording cancels this transfer.
                if (self.cfg.get("language") == "groq-auto") != multilingual or not self.cfg.get(consent, False):
                    self.push_state("idle")
                    break

                self.push_state("thinking", "transcribing…")
                self._cloud_voice_active = True
                self.bus.push({"type": "cloud_voice", "active": True, "mode": "transcribe"})
                try:
                    text = (self.listener.transcribe_multilingual(wav, self.cfg.get("groq_speech_key", ""))
                            if multilingual else self.listener.transcribe(wav, self.cfg.get("language", "en-US")))
                except Exception as exc:
                    if cancel_event and cancel_event.is_set():
                        break
                    self.push_state("idle")
                    self._cloud_voice_active = False
                    self.bus.push({"type": "cloud_voice", "active": False})
                    self.bus.push({"type": "error",
                                   "text": ("Groq transcription failed. Check your speech API key, connection and account limits."
                                            if multilingual else
                                            f"Speech recognition failed ({type(exc).__name__}). Check your connection.")})
                    break

                if cancel_event and cancel_event.is_set():
                    break

                if not text:
                    self.push_state("idle")
                    self._cloud_voice_active = False
                    self.bus.push({"type": "cloud_voice", "active": False})
                    self.bus.push({"type": "hint", "text": "I could not make out what you said."})
                    break

                self._cloud_voice_active = False
                self.bus.push({"type": "cloud_voice", "active": False})
                if reason == "dictation":
                    try:
                        result = self.brain.dictation.insert(target, text, cancel_event)
                    except Exception:
                        result = "I could not insert the dictation into that field."
                    self.bus.push({"type": "hint", "text": result})
                    break
                preferred = "en-US" if multilingual else self.cfg.get("language", "en-US")
                locale = choose_locale(text, preferred)
                if not self.cfg.get("voice"):
                    # Honor a configured voice. Only select a fallback when none is set.
                    fallback = next((item["id"] for item in VOICES if item["id"].startswith(locale + "-")), None)
                    if fallback:
                        self.speaker.update(voice=fallback)
                self.bus.push({"type": "heard", "text": text, "locale": locale})
                self._listening = False
                self.reply(text, source="chat" if reason == "chat" else "companion",
                           cancel_event=cancel_event)
                self.speaker.wait_idle(60)
                self._listening = True

                if push_to_talk:
                    break
                if not (self.cfg.get("continuous") and reason == "auto" and not self._no_voice):
                    break
                self._turn += 1
                if self._turn >= int(self.cfg.get("auto_turns", 3)):
                    break

            self._listening = False
            self.push_state("idle")
        finally:
            self._dictating = False
            self._voice_level = 0.0
            self._listening = False
            self._cloud_voice_active = False
            self.bus.push({"type": "cloud_voice", "active": False})
            if push_to_talk:
                self._push_to_talk_stop.set()
            self._listen_lock.release()

    def listen_async(self, reason: str = "manual") -> bool:
        with self._voice_turn_guard:
            if self._voice_cancel is not None or self._listen_lock.locked():
                return False
            cancel = threading.Event()
            self._voice_cancel = cancel
        def run_turn() -> None:
            try:
                self.listen(reason, cancel)
            finally:
                with self._voice_turn_guard:
                    if self._voice_cancel is cancel:
                        self._voice_cancel = None
        threading.Thread(target=run_turn, daemon=True, name="helpie-listen").start()
        return True

    def start_push_to_talk(self, still_held=None) -> None:
        """Start one microphone turn that ends when Space is released."""
        with self._push_to_talk_guard:
            if not self._push_to_talk_stop.is_set() or self._listen_lock.locked():
                return
            self._push_to_talk_stop.clear()
            audit.log("Started push-to-talk voice input", source="voice")
            if still_held is not None and not still_held():
                self._push_to_talk_stop.set()
                return
            if not self.listen_async("push_to_talk"):
                self._push_to_talk_stop.set()

    def stop_push_to_talk(self) -> None:
        """Stop push-to-talk capture; any captured phrase is then transcribed."""
        if not self._push_to_talk_stop.is_set():
            audit.log("Stopped push-to-talk voice input", source="voice")
        self._push_to_talk_stop.set()

    def cancel_voice(self) -> None:
        with self._voice_turn_guard:
            if self._voice_cancel is not None:
                self._voice_cancel.set()
        self.stop_push_to_talk()
        self.cancel_speech_presentation()

    def cancel_turns(self) -> None:
        viewport_guard.stop()
        with self._turns_lock:
            for cancel in self._active_turns:
                cancel.set()
                turn = getattr(self, "_active_streams", {}).pop(cancel, None)
                if turn:
                    self.bus.push({"type": "stream_cancel", "turn": turn})
        owner = getattr(self, "_stream_speech_owner", None)
        if owner is not None:
            self._cancel_stream_speech(owner)

    # -- settings -------------------------------------------------------- #
    def public_cfg(self) -> dict:
        safe = {k: v for k, v in self.cfg.items()
                if k not in ("api_key", "openai_key", "wake_word_access_key", "groq_speech_key")
                and k not in ("api_key_enc", "openai_key_enc", "wake_word_access_key_enc", "groq_speech_key_enc")}
        safe["teaching_v1"] = teaching_profile.normalize(self.cfg.get("teaching_v1"))
        safe["has_key"] = bool(self.cfg.get("api_key"))
        safe["key_hint"] = ("•" * 6 + self.cfg["api_key"][-4:]) if self.cfg.get("api_key") else ""
        # Ollama settings
        safe["ollama_url"] = self.cfg.get("ollama_url", "http://localhost:11434")
        safe["ollama_model"] = self.cfg.get("ollama_model", "llama3.2")
        # OpenAI-compatible settings
        safe["openai_url"] = self.cfg.get("openai_url", "")
        safe["openai_model"] = self.cfg.get("openai_model", "")
        # OpenAI key hint
        openai_key = self.cfg.get("openai_key", "")
        safe["openai_key_hint"] = ("•" * 6 + openai_key[-4:]) if openai_key else ""
        safe["has_openai_key"] = bool(openai_key)
        safe["has_groq_speech_key"] = bool(self.cfg.get("groq_speech_key"))
        safe["has_screen_context_consent"] = bool(self.cfg.get("screen_context_consent"))
        safe["has_wake_word_key"] = bool(self.cfg.get("wake_word_access_key"))
        try:
            safe["autostart"] = autostart.enabled()
        except Exception:
            safe["autostart"] = False
        # Weather for tiny-window dashboard (best effort, never blocks init)
        try:
            safe["weather"] = actions.weather(self.cfg.get("city", ""), timeout=3.0)
        except Exception:
            safe["weather"] = ""
        return safe

    def update_settings(self, patch: dict, *, broadcast: bool = True,
                        clear_credential: str = "") -> dict:
        with llm.ollama_authority_lock:
            return self._update_settings(patch, broadcast=broadcast, clear_credential=clear_credential)

    def _update_settings(self, patch: dict, *, broadcast: bool = True,
                         clear_credential: str = "") -> dict:
        if clear_credential and clear_credential not in REMOVABLE_CREDENTIALS:
            raise ValueError("Unknown credential")
        previous_cfg = dict(self.cfg)
        self.cfg = dict(self.cfg)
        allowed = {"teaching_v1", "user_name", "provider", "api_key", "model", "voice", "rate", "volume",
                   "mic_index", "language", "cloud_speech_consent", "groq_speech_consent", "groq_speech_key", "cloud_tts_consent",
                   "screen_context_consent", "companion_live_view_consent", "lesson_memory_consent", "suggest_next",
                   "screen_capture_target", "screen_capture_target_id",
                   "screen_capture_region",
                   "wake_word", "wake_word_access_key",
                   "auto_listen", "continuous", "auto_turns",
                   "city", "check_updates", "background_apps",
                   "theme", "ollama_url", "ollama_model", "ollama_auto_start", "openai_url", "openai_key", "openai_model"}
        for key, value in (patch or {}).items():
            if key in allowed:
                if key == "teaching_v1":
                    if not isinstance(value, dict):
                        continue
                    value = teaching_profile.normalize(value)
                # Empty password inputs mean "keep the saved credential".
                if key in {"api_key", "openai_key", "wake_word_access_key", "groq_speech_key"} and not value:
                    continue
                if key == "provider" and value not in ("gemini", "ollama", "openai"):
                    continue
                if key == "language" and value not in {item["id"] for item in LANGUAGES}:
                    continue
                if key == "groq_speech_key" and (not isinstance(value, str) or len(value) > 512):
                    continue
                if key in {"screen_context_consent", "companion_live_view_consent", "lesson_memory_consent", "suggest_next",
                           "cloud_speech_consent", "groq_speech_consent", "cloud_tts_consent", "ollama_auto_start"}:
                    if not isinstance(value, bool):
                        continue
                if key == "screen_capture_target" and value not in (
                        "picker", "region"):
                    continue
                if key == "screen_capture_target_id" and (
                        not isinstance(value, str) or len(value) > 128):
                    continue
                if key == "screen_capture_region":
                    if not isinstance(value, dict):
                        continue
                    raw_values = [value.get(field) for field in ("x", "y", "width", "height")]
                    if any(isinstance(number, bool) or not isinstance(number, (int, float))
                           for number in raw_values):
                        continue
                    try:
                        x, y, width, height = (float(number) for number in raw_values)
                    except (KeyError, TypeError, ValueError):
                        continue
                    if (not all(0 <= number <= 1 for number in (x, y, width, height))
                            or width <= 0 or height <= 0 or x + width > 1 or y + height > 1):
                        continue
                self.cfg[key] = value
                if key == "api_key":
                    self.cfg["api_key_env_disabled"] = False
        if clear_credential:
            self.cfg[clear_credential] = ""
            if clear_credential == "api_key":
                self.cfg["api_key_env_disabled"] = True
            elif clear_credential == "groq_speech_key":
                self.cfg["groq_speech_consent"] = False
            elif clear_credential == "wake_word_access_key":
                self.cfg["wake_word"] = False
        # Companion capture is a narrower permission inside full-chat screen
        # consent. Never persist it enabled after the broader permission is off.
        if not self.cfg.get("screen_context_consent", False):
            self.cfg["companion_live_view_consent"] = False
        if not (self.cfg.get("screen_context_consent") and self.cfg.get("companion_live_view_consent")):
            viewport_guard.stop()
        if isinstance(patch, dict) and "autostart" in patch:
            autostart.set_enabled(bool(patch.get("autostart")))
        try:
            config.save(self.cfg)
        except Exception:
            self.cfg = previous_cfg
            raise
        if previous_cfg.get("lesson_memory_consent") != self.cfg.get("lesson_memory_consent"):
            try:
                with self._recall_lock:
                    self.history.set_recall_enabled(self.cfg.get("lesson_memory_consent") is True)
            except OSError as exc:
                if self.cfg.get("lesson_memory_consent") is True:
                    self.cfg = previous_cfg
                    config.save(self.cfg)
                raise RuntimeError("Could not update saved lesson links.") from exc
        actions.set_background_mode(bool(self.cfg.get("background_apps", True)))
        actions.set_screen_context_consent(bool(self.cfg.get("screen_context_consent", False)))
        actions.set_screen_capture_target(
            str(self.cfg.get("screen_capture_target", "picker")),
            str(self.cfg.get("screen_capture_target_id", "")),
            self.cfg.get("screen_capture_region"),
        )
        live_view_allowed = bool(self.cfg.get("screen_context_consent", False)
                                 and self.cfg.get("companion_live_view_consent", False))
        previous_live_view_allowed = bool(previous_cfg.get("screen_context_consent", False)
                                          and previous_cfg.get("companion_live_view_consent", False))
        if ((previous_cfg.get("screen_context_consent") and not self.cfg.get("screen_context_consent"))
                or (previous_live_view_allowed and not live_view_allowed)):
            self.cancel_turns()
        if not live_view_allowed and (previous_live_view_allowed
                                      or self._live_capture_status.get("active")):
            with self._live_capture_lock:
                try:
                    import shell
                    shell.stop_live_capture()
                except Exception:
                    pass
                self._live_capture_status = {
                    "state": "off", "active": False, "frame_ready": False,
                    "target": "", "captured_at_ms": "",
                }
                self._live_capture_last_check = 0.0
            audit.log("Stopped local companion screen capture", source="screen")
        # Restart wake word if settings changed
        if "wake_word" in patch or "wake_word_access_key" in patch or "mic_index" in patch or clear_credential == "wake_word_access_key":
            self._stop_wake_word()
            self._start_wake_word()
        self.brain.refresh(self.cfg)
        if any(previous_cfg.get(key) != self.cfg.get(key)
               for key in ("provider", "ollama_url", "ollama_auto_start")):
            with self._ollama_status_lock:
                self._ollama_generation += 1
                self._ollama_status = "disabled"
            self.request_ollama_start()
        if previous_cfg.get("ollama_auto_start") != self.cfg.get("ollama_auto_start"):
            audit.log("Changed Ollama automatic startup permission", source="settings")
        self._ensure_speech_sync()
        with self._speech_schedule_lock:
            cloud_consent = bool(self.cfg.get("cloud_tts_consent", False))
            if self.speaker.cloud_consent is True and not cloud_consent:
                self.cancel_speech_presentation()
            self.speaker.update(self.cfg.get("voice"), self.cfg.get("rate"), self.cfg.get("volume"),
                                cloud_consent=cloud_consent)
        if previous_cfg.get("suggest_next", False) != self.cfg.get("suggest_next", False):
            audit.log("Changed next-step suggestion setting", source="settings")
        if teaching_profile.normalize(previous_cfg.get("teaching_v1")) != teaching_profile.normalize(self.cfg.get("teaching_v1")):
            audit.log("Changed learning preferences", source="settings")
        if broadcast:
            self.bus.push({"type": "settings", "value": self.public_cfg()})
        return self.public_cfg()

    # -- lifecycle ------------------------------------------------------- #
    def shutdown(self) -> None:
        with llm.ollama_authority_lock:
            self._closing = True
        viewport_guard.stop()
        self.scribble.cancel()
        self.cancel_voice()
        self.recycle_broker.cancel()
        self.ui_action_drafts.cancel()
        self.desktop_plan_drafts.cancel()
        self.desktop_tasks.cancel_all()
        self.desktop_actions.cancel()
        self.window_selections.clear()
        try:
            import shell
            shell.stop_live_capture()
        except Exception:
            pass
        try:
            self.speaker.close()
        except Exception:
            pass
        self._stop_wake_word()
        try:
            self.plugins.shutdown()
        except Exception:
            pass
        try:
            import keyboard

            keyboard.unhook_all()
        except Exception:
            pass
        try:
            import wintools

            wintools.close_browser_window()
        except Exception:
            pass
        threading.Timer(0.3, lambda: os._exit(0)).start()


# --------------------------------------------------------------------------- #
#  HTTP handler
# --------------------------------------------------------------------------- #
class Handler(BaseHTTPRequestHandler):
    app: App

    server_version = "Helpie/1.0"

    def parse_request(self):
        valid = super().parse_request()
        metrics = getattr(self.app, "metrics", None)
        if valid and metrics:
            metrics.request()
        return valid

    def log_message(self, fmt: str, *args) -> None:  # keep the console clean
        return

    # -- helpers --------------------------------------------------------- #
    def _send(self, status: int, body: bytes, content_type: str = "application/json") -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("X-Frame-Options", "DENY")
        if content_type.lower().startswith("text/html"):
            self.send_header(
                "Content-Security-Policy",
                "default-src 'self'; base-uri 'none'; object-src 'none'; "
                "frame-ancestors 'none'; form-action 'self'; script-src 'self'; "
                "style-src 'self' 'unsafe-inline'; img-src 'self' data: blob:; "
                "font-src 'self' data:; media-src 'self' data: blob:; connect-src 'self'",
            )
        self.end_headers()
        try:
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionAbortedError):
            pass

    def _json(self, data: dict, status: int = 200) -> None:
        self._send(status, json.dumps(data, ensure_ascii=False).encode("utf-8"))

    def _body(self) -> dict:
        lengths = self.headers.get_all("Content-Length", [])
        if len(lengths) > 1 or self.headers.get("Transfer-Encoding"):
            raise ValueError("invalid request framing")
        raw_length = lengths[0].strip() if lengths else "0"
        if (not raw_length or len(raw_length) > 10
                or any(character < "0" or character > "9" for character in raw_length)):
            raise ValueError("invalid Content-Length")
        length = int(raw_length)
        if length > MAX_REQUEST_BODY:
            raise OverflowError("request body too large")
        if length == 0:
            return {}
        try:
            raw = self.rfile.read(length)
            if len(raw) != length:
                raise ValueError("incomplete request body")
            body = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError, RecursionError) as exc:
            raise ValueError("invalid JSON request body") from exc
        if not isinstance(body, dict):
            raise ValueError("request body must be a JSON object")
        return body

    def _trusted_local_request(self) -> bool:
        """Reject DNS-rebinding and cross-origin requests to this loopback server."""
        port = int(self.server.server_address[1])
        expected_host = f"127.0.0.1:{port}"
        hosts = self.headers.get_all("Host", [])
        host = hosts[0].strip().lower() if len(hosts) == 1 else ""
        if host != expected_host:
            self.close_connection = True
            self._json({"error": "invalid host"}, 421)
            return False

        origins = self.headers.get_all("Origin", [])
        if len(origins) > 1:
            self.close_connection = True
            self._json({"error": "invalid origin"}, 403)
            return False
        origin = origins[0] if origins else None
        expected_origin = f"http://{expected_host}"
        if origin and origin.strip().lower() != expected_origin:
            self.close_connection = True
            self._json({"error": "invalid origin"}, 403)
            return False
        return True

    def _authorized_api(self) -> bool:
        token = self.headers.get("X-Helpie-Token", "")
        expected = getattr(self.app, "api_token", "")
        if expected and hmac.compare_digest(token.encode("utf-8"), expected.encode("ascii")):
            return True
        self.close_connection = True
        self._json({"error": "unauthorized"}, 403)
        return False

    def _static(self, path: str) -> None:
        relative = path.lstrip("/") or "index.html"
        root = UI_DIR.resolve()
        target = (root / relative).resolve()
        try:
            target.relative_to(root)
        except ValueError:
            self._json({"error": "not found"}, 404)
            return
        if not target.is_file():
            self._json({"error": "not found"}, 404)
            return
        content_type = mimetypes.guess_type(str(target))[0] or "application/octet-stream"
        if target.suffix in {".html", ".css", ".js"}:
            content_type += "; charset=utf-8"
        content = target.read_bytes()
        if target == root / "index.html":
            content = content.replace(b"__HELPIE_API_TOKEN__", self.app.api_token.encode("ascii"))
            content = content.replace(b"__HELPIE_SESSION_ID__", self.app.session_id.encode("ascii"))
            delays = ",".join(str(round(retry_delay(i) * 1000)) for i in range(5))
            content = content.replace(b"__HELPIE_RETRY_DELAYS__", delays.encode("ascii"))
        self._send(200, content, content_type)

    # -- routes ---------------------------------------------------------- #
    def do_GET(self) -> None:
        if not self._trusted_local_request():
            return
        parsed = urlparse(self.path)
        path = parsed.path
        query = parse_qs(parsed.query)
        app = self.app

        if path.startswith("/api/"):
            if path != "/api/health" and not self._authorized_api():
                return
            if path == "/api/ollama/status":
                self._json({"status": app.ollama_status()})
                return
            if path == "/api/recycle/history":
                audit.log("Viewed Recycle Bin activity", source="files")
                self._json({"available": app.recycle_broker.available(),
                            "items": app.recycle_broker.recent()})
                return
            if path == "/api/microphones":
                self._json({"mics": list_microphones()})
                return
            if path == "/api/init":
                current = app.history.current_chat()
                self._json({
                    "settings": app.public_cfg(),
                    "voices": VOICES,
                    "languages": LANGUAGES,
                    "version": updater.current_version(),
                    "state": app.state,
                    "chats": app.history.list_chats(),
                    "current_chat": current["id"],
                    "chat": current,
                    "reminders": app.reminders.list(),
                    "memory": memory.list_items(),
                    "plugins": app.plugins.list_plugins(),
                    "last_event": app.bus.last_id(),
                })
                return
            if path == "/api/history":
                chat_id = (query.get("chat", [""])[0] or "").strip()
                if chat_id:
                    chat = app.history.get(chat_id)
                    if not chat:
                        self._json({"error": "chat not found"}, 404)
                        return
                    self._json({"chat": chat})
                    return
                self._json({"chats": app.history.list_chats()})
                return
            if path == "/api/reminders":
                self._json({"reminders": app.reminders.list()})
                return
            if path == "/api/memory":
                self._json({"memory": memory.list_items()})
                return
            if path == "/api/events":
                after = int(query.get("after", ["0"])[0] or 0)
                self._json({"events": app.bus.since(after)})
                return
            if path == "/api/notes":
                self._json({"notes": list(reversed(actions.notes_list()))})
                return
            if path == "/api/visual-notes":
                try:
                    self._json({"notes": visual_notes.list_notes()})
                except (OSError, ValueError):
                    self._json({"error": "visual notes could not be read"}, 500)
                return
            if path == "/api/recall":
                thread = parse_qs(urlparse(self.path).query).get("thread", [""])[0]
                try:
                    note = app.recalled_visual_note(thread)
                    self._json({"thread": thread, "note": {"id": note["id"], "title": note["title"]} if note else None})
                except (OSError, ValueError):
                    self._json({"error": "Recall could not be read."}, 500)
                return
            if path == "/api/visual-notes/current":
                self._json({"items": app.latest_visual_answer()})
                return
            if path.startswith("/api/note-cards/") and path.endswith("/progress"):
                card_id = path.split("/")[-2]
                if not visual_notes.get_live_card(card_id):
                    self._json({"error": "Paper card not found."}, 404)
                    return
                self._json({"progress": app.card_speech_progress(card_id),
                            "lesson": app.card_lesson_progress(card_id)})
                return
            if path.startswith("/api/note-cards/"):
                card = visual_notes.get_card(path.rsplit("/", 1)[-1])
                if card and card.get("retired"):
                    card = None
                self._json({"card": card, "progress": app.card_speech_progress(card["id"]),
                            "teaching_v1": teaching_profile.normalize(getattr(app, "cfg", {}).get("teaching_v1")),
                            "can_remember": bool(app.history.recall_enabled and card.get("thread")
                                                 and card["thread"] == app.history.current),
                            "lesson": app.card_lesson_progress(card["id"])} if card else {"error": "Paper card not found."},
                           200 if card else 404)
                return
            if path.startswith("/api/visual-notes/"):
                note_id = path.rsplit("/", 1)[-1]
                try:
                    note = visual_notes.get_note(note_id)
                except (OSError, ValueError):
                    self._json({"error": "visual note could not be read"}, 500)
                    return
                if not note:
                    self._json({"error": "visual note not found"}, 404)
                    return
                self._json({"note": note})
                return
            if path == "/api/update/check":
                self._json(updater.check())
                return
            if path == "/api/health":
                self._json({"ok": True, "version": updater.current_version(),
                            "session_id": app.session_id})
                return
            if path == "/api/metrics":
                self._json(app.metrics.summary())
                return
            if path == "/api/guide/status":
                self._json({"available": app.brain.can_continue_guide()})
                return
            if path == "/api/overlay/state":
                self._json({"state": app.state,
                            "speech_error": app._speech_error if time.monotonic() < app._speech_error_until else "",
                            "voice_level": app._voice_level if app.state in {"listening", "hearing"} else 0.0,
                            "speech_level": app._speech_level if app.state == "speaking" else None,
                            "cloud_voice_active": app._cloud_voice_active,
                            "screen_frame_transfer": dict(app._screen_frame_transfer),
                            "capture_session": app.overlay_capture_status(),
                            "screen_access_enabled": bool(
                                app.cfg.get("screen_context_consent", False)
                                and app.cfg.get("companion_live_view_consent", False)
                            ),
                            "pointer_echo": app.pointer_position(),
                            "visual_annotations": app.current_visual_annotations()})
                return
            if path == "/api/plugins":
                self._json({"plugins": app.plugins.list_plugins()})
                return
            if path == "/api/plugins/discover":
                self._json({"plugins": app.plugins.discover()})
                return
            if path == "/api/routines":
                self._json({"routines": routines.list_routines()})
                return
            if path == "/api/routines/templates":
                self._json({"templates": routines.list_templates()})
                return
            if path == "/api/audit":
                try:
                    limit = int(query.get("limit", ["200"])[0])
                except (TypeError, ValueError):
                    limit = 200
                source = (query.get("source", [""])[0] or "").strip()
                self._json({"entries": audit.tail(limit, source), "stats": audit.stats()})
                return
            if path == "/api/weather":
                city = str(app.cfg.get("city", "")).strip()
                try:
                    weather_text = actions.weather(city)
                    self._json({"city": city or "auto", "weather": weather_text})
                except Exception:
                    self._json({"city": city or "auto", "weather": "Weather unavailable."})
                return
            self._json({"error": "unknown endpoint"}, 404)
            return

        self._static(path)

    def do_POST(self) -> None:
        if not self._trusted_local_request():
            return
        parsed = urlparse(self.path)
        path = parsed.path
        if path.startswith("/api/note-cards/native-closed/"):
            tokens = self.headers.get_all("X-Helpie-Control-Token", [])
            expected = os.environ.get("HELPIE_CONTROL_TOKEN", "")
            card_id = path.rsplit("/", 1)[-1]
            if (len(tokens) != 1 or not expected or not hmac.compare_digest(tokens[0].encode("utf-8"), expected.encode("utf-8"))
                    or not re.fullmatch(r"[0-9a-f]{32}", card_id)):
                self._json({"error": "unauthorized"}, 403)
                return
            self.app.discard_paper_card(card_id)
            self._json({"ok": True})
            return
        if not self._authorized_api():
            return
        try:
            body = self._body()
        except OverflowError:
            self.close_connection = True
            self._json({"error": "request body too large"}, 413)
            return
        except ValueError:
            self.close_connection = True
            self._json({"error": "invalid request body"}, 400)
            return
        app = self.app

        if path == "/api/lesson/control":
            card_id, epoch, command = body.get("card_id"), body.get("epoch"), body.get("command")
            if (set(body) != {"card_id", "epoch", "command"}
                    or not isinstance(card_id, str) or not re.fullmatch(r"[0-9a-f]{32}", card_id)
                    or type(epoch) is not int or epoch < 0
                    or not isinstance(command, str)
                    or command not in lesson_session.LessonSession.COMMANDS | {"explain"}):
                self._json({"error": "Invalid lesson control."}, 400)
                return
            try:
                state = app.lesson_control(card_id, command, epoch)
            except lesson_session.StaleLesson:
                self._json({"error": "Lesson has changed."}, 409)
                return
            except KeyError:
                self._json({"error": "Active lesson not found."}, 404)
                return
            audit.log("Controlled a lesson", source="notes")
            self._json({"lesson": state})
            return

        if path in ("/api/file-review/confirm-review", "/api/file-review/cancel-review"):
            if path.endswith("/cancel-review"):
                app.file_review_drafts.cancel()
                audit.log("Cancelled read-only file review", source="files")
                self._json({"ok": True})
                return
            try:
                app.file_review_drafts.confirm(body.get("token"))
            except (OSError, ValueError):
                self._json({"error": "Review expired, changed, or could not be verified."}, 409)
                return
            audit.log("Confirmed read-only file review", source="files")
            self._json({"ok": True, "deleted": False})
            return
        if path in ("/api/file-review/preview", "/api/file-review/recheck", "/api/file-review/prepare-review"):
            roots = {"downloads": "Downloads", "desktop": "Desktop", "documents": "Documents"}
            folder = body.get("folder")
            kind = body.get("kind")
            if not isinstance(folder, str) or folder not in roots or kind not in ("files", "duplicates", "empty_folders"):
                self._json({"error": "Choose a supported folder and review type."}, 400)
                return
            try:
                root = Path.home() / roots[folder]
                if path.endswith("/preview"):
                    result = file_review.preview(root, kind)
                elif path.endswith("/recheck"):
                    result = file_review.recheck(root, kind, body.get("selected"))
                else:
                    result = {"token": app.file_review_drafts.prepare(root, kind, body.get("selected")),
                              "expires_in_seconds": file_review.DRAFT_SECONDS}
            except (OSError, ValueError):
                self._json({"error": "The selected folder could not be reviewed."}, 400)
                return
            audit.log("Reviewed files without deletion" if path.endswith("/preview")
                      else "Prepared read-only file review" if path.endswith("/prepare-review")
                      else "Rechecked files without deletion", source="files")
            self._json(result)
            return
        if path == "/api/voice/select":
            voice = body.get("voice")
            if not isinstance(voice, str) or voice not in {item["id"] for item in VOICES}:
                self._json({"error": "Choose an available voice."}, 400)
                return
            app.update_settings({"voice": voice}, broadcast=False)
            audit.log("Changed answering voice", source="settings")
            self._json({"voice": voice})
            return
        if path == "/api/voice/output":
            enabled = body.get("cloud_tts_consent")
            if not isinstance(enabled, bool):
                self._json({"error": "Choose whether to enable online speech."}, 400)
                return
            app.update_settings({"cloud_tts_consent": enabled}, broadcast=False)
            audit.log("Changed online speech setting", source="settings")
            self._json({"cloud_tts_consent": enabled})
            return
        if path == "/api/ask":
            text = str(body.get("text", "")).strip()
            source = str(body.get("source", "chat"))
            answer = app.reply(text, source="companion" if source == "companion" else "chat")
            self._json({"reply": answer})
            return
        if path == "/api/listen":
            reason = str(body.get("reason", "chat"))
            app.listen_async("companion" if reason == "companion" else "chat")
            self._json({"ok": True})
            return
        if path == "/api/listen/start":
            app.start_push_to_talk()
            self._json({"ok": True})
            return
        if path == "/api/listen/stop":
            app.stop_push_to_talk()
            self._json({"ok": True})
            return
        if path == "/api/stop":
            app.scribble.cancel()
            app.cancel_turns()
            app.cancel_voice()
            app.recycle_broker.cancel()
            app.ui_action_drafts.cancel()
            if getattr(app, "desktop_plan_drafts", None):
                app.desktop_plan_drafts.cancel()
            if getattr(app, "desktop_tasks", None):
                app.desktop_tasks.cancel_all()
            app.desktop_actions.cancel()
            app.window_selections.clear()
            app.brain.cancel_model_proposal()
            app.brain.pending = None
            app.clear_visual_annotations()
            try:
                import shell
                shell.request("hide-overlay")
                shell.stop_live_capture()
            except Exception:
                pass
            with app._live_capture_lock:
                app._live_capture_status = {"state": "off", "active": False, "frame_ready": False,
                                            "target": "", "captured_at_ms": ""}
            app.push_state("idle")
            self._json({"ok": True})
            return
        if path == "/api/overlay/annotations/clear":
            app.clear_visual_annotations()
            self._json({"ok": True})
            return
        if path == "/api/screen/preview":
            if not app.cfg.get("screen_context_consent", False):
                self._json({"error": "screen access is off"}, 403)
                return
            monitor_id = body.get("monitor_id", "")
            if not isinstance(monitor_id, str) or len(monitor_id) > 128:
                self._json({"error": "invalid capture target"}, 400)
                return
            previous_state = app.state
            preview_cancel = threading.Event()
            with app._turns_lock:
                app._active_turns.add(preview_cancel)
            app.push_state("capturing")
            try:
                preview = actions.capture_screen_preview(monitor_id)
            finally:
                with app._turns_lock:
                    app._active_turns.discard(preview_cancel)
                if not preview_cancel.is_set():
                    app.push_state(previous_state if previous_state != "capturing" else "idle")
            if preview_cancel.is_set() or not app.cfg.get("screen_context_consent", False) or not preview:
                self._json({"error": "capture was canceled or unavailable"}, 409)
                return
            try:
                audit.log("Previewed a Windows capture selection", monitor_id or "system picker",
                          source="screen")
            except Exception:
                pass
            self._json({"image": base64.b64encode(preview).decode("ascii")})
            return
        if path == "/api/overlay/hide":
            import shell

            app.scribble.cancel()
            app.cancel_turns()
            app.cancel_voice()
            app.recycle_broker.cancel()
            app.ui_action_drafts.cancel()
            if getattr(app, "desktop_plan_drafts", None):
                app.desktop_plan_drafts.cancel()
            if getattr(app, "desktop_tasks", None):
                app.desktop_tasks.cancel_all()
            app.desktop_actions.cancel()
            app.window_selections.clear()
            app.brain.cancel_model_proposal()
            app.brain.pending = None
            app.clear_visual_annotations()
            ok = shell.request("hide-overlay")
            if app._live_capture_status.get("active"):
                audit.log("Stopped local companion screen capture", source="screen")
                app._live_capture_status = {
                    "state": "off", "active": False, "frame_ready": False,
                    "target": "", "captured_at_ms": "",
                }
            self._json({"ok": ok})
            return
        if path == "/api/ollama/retry":
            if app.cfg.get("provider") != "ollama" or app.cfg.get("ollama_auto_start") is not True:
                self._json({"error": "Automatic Ollama startup is disabled."}, 403)
                return
            audit.log("Retried local Ollama startup", source="settings")
            self._json({"status": app.request_ollama_start()})
            return
        if path == "/api/ollama/models":
            # Only inspect the saved local address. This route never starts or downloads a model.
            vision = body.get("vision") is True
            models = llm.list_ollama_models(app.cfg.get("ollama_url", ""))
            audit.log("Checked installed local Ollama models", ok=models is not None, source="settings")
            if models is None:
                self._json({"error": "Could not read installed models from the saved local address."}, 503)
            else:
                self._json({"models": models, "suggested": llm.select_model(
                    app.cfg.get("ollama_model", ""), models, vision)})
            return
        if path == "/api/settings":
            try:
                settings = app.update_settings(body)
            except RuntimeError as exc:
                self._json({"error": str(exc)}, 503)
                return
            self._json({"settings": settings})
            return
        if path == "/api/settings/credentials/remove":
            credential = body.get("credential")
            if not isinstance(credential, str) or credential not in REMOVABLE_CREDENTIALS:
                self._json({"error": "Unknown credential"}, 400)
                return
            try:
                settings = app.update_settings({}, broadcast=False, clear_credential=credential)
            except (RuntimeError, OSError):
                self._json({"error": "Could not remove the credential."}, 503)
                return
            audit.log("Removed saved credential", source="settings")
            self._json({"settings": settings})
            return
        if path == "/api/test_voice":
            app.speaker.say(str(body.get("text") or "Hi, I'm Helpie. This is how I sound."))
            self._json({"ok": True})
            return
        if path == "/api/notes/clear":
            self._json({"error": "Ask Helpie to clear notes in chat, then confirm the request."}, 403)
            return
        if path in {"/api/recall/reopen", "/api/recall/forget"}:
            thread, note_id = body.get("thread"), body.get("note_id")
            try:
                with app._recall_lock, app.history._lock:
                    note = app.recalled_visual_note(thread)
                    if not note or note["id"] != note_id:
                        self._json({"error": "This chat's saved lesson is unavailable."}, 404)
                        return
                    if "card_id" in body or "revision" in body:
                        card = app.resolve_live_card(thread, body.get("card_id"), body.get("revision"))
                        if not card or card.get("note_id") != note_id:
                            self._json({"error": "This card has changed."}, 404)
                            return
                    if path.endswith("/forget"):
                        app.history.forget_thread_note(thread)
                        audit.log("Forgot a chat lesson link", source="notes")
                        app.bus.push({"type": "recall"})
                        self._json({"ok": True})
                    else:
                        opened = app.present_card(note["title"], note.get("body", ""),
                                                  note["visual_items"], note["strokes"], note["id"], thread=thread)
                        if opened:
                            audit.log("Reopened a chat lesson", source="notes")
                        self._json({"ok": opened}, 200 if opened else 503)
            except (OSError, ValueError):
                self._json({"error": "Recall could not be opened."}, 500)
            return
        if path == "/api/note-cards/open":
            try:
                note_id = body.get("note_id")
                if body.get("latest") is True:
                    with getattr(app, "_recall_lock", nullcontext()):
                        with app._paper_lock:
                            latest = (app._paper_answer if app._paper_thread == app.history.current else None)
                            thread = app._paper_thread
                            response_id = app._latest_paper_response_id(latest) if latest else None
                        if not latest:
                            self._json({"error": "No recent answer."}, 404)
                            return
                        opened = app.present_card(**latest, thread=thread, response_id=response_id)
                elif note_id:
                    note = visual_notes.get_note(note_id)
                    if not note:
                        self._json({"error": "Visual note not found."}, 404)
                        return
                    opened = app.present_card(note["title"], note.get("body", ""),
                                              note["visual_items"], note["strokes"], note["id"])
                else:
                    response_id = body.get("response_id")
                    if response_id is not None:
                        if ("card_id" in body or "revision" in body) and (
                                not isinstance(body.get("card_id"), str)
                                or type(body.get("revision")) is not int):
                            self._json({"error": "This card has changed."}, 404)
                            return
                        opened = app.open_response_card(response_id, card_id=body.get("card_id"),
                                                        revision=body.get("revision"))
                        if opened is None:
                            self._json({"error": "This answer is unavailable in the current chat."}, 404)
                            return
                    else:
                        opened = app.present_card(body.get("title", "Helpie answer"), body.get("body", ""))
            except (ValueError, TypeError):
                self._json({"error": "Invalid paper card."}, 400)
                return
            self._json({"ok": opened}, 200 if opened else 503)
            return
        if path == "/api/note-cards/close":
            card_id = body.get("id")
            if not isinstance(card_id, str) or not re.fullmatch(r"[0-9a-f]{32}", card_id):
                self._json({"error": "Invalid paper card."}, 400)
                return
            closed = desktop_shell.request("card-close-" + card_id)
            if closed:
                app.discard_paper_card(card_id)
                audit.log("Closed a desktop paper card", source="notes")
            self._json({"ok": closed}, 200 if closed else 503)
            return
        if path == "/api/visual-notes/save":
            try:
                note = app.save_visual_note(body)
            except ValueError as exc:
                self._json({"error": str(exc)}, 400)
                return
            except OSError:
                self._json({"error": "visual note could not be saved"}, 500)
                return
            audit.log("Saved a visual note", source="notes")
            if note.get("lesson_linked"):
                audit.log("Linked a saved lesson to its chat", source="notes")
                app.bus.push({"type": "recall"})
            self._json({"note": note})
            return
        if path == "/api/visual-notes/exported":
            audit.log("Exported a visual note", source="notes")
            self._json({"ok": True})
            return
        if path == "/api/visual-notes/delete":
            try:
                removed = app.delete_visual_note(str(body.get("id", "")))
            except ValueError as exc:
                self._json({"error": str(exc)}, 400)
                return
            except OSError:
                self._json({"error": "visual note could not be deleted"}, 500)
                return
            if not removed:
                self._json({"error": "visual note not found"}, 404)
                return
            audit.log("Deleted a visual note", source="notes")
            app.bus.push({"type": "recall"})
            self._json({"ok": True})
            return
        if path == "/api/new_chat":
            with app._chat_selection_lock:
                app.cancel_turns()
                app.brain.cancel_model_proposal()
                app.brain.llm.reset()
                app.brain.pending = None
                chat = app.history.new_chat()
                app.bus.push({"type": "history", "chats": app.history.list_chats()})
                after = app.bus.push({"type": "chat_selected", "chat": chat})
            self._json({"ok": True, "chat": chat, "event_after": after})
            return
        if path == "/api/history/select":
            with app._chat_selection_lock:
                chat = app.history.select(str(body.get("id", "")))
                if not chat:
                    self._json({"error": "chat not found"}, 404)
                    return
                app.cancel_turns()
                app.brain.cancel_model_proposal()
                app.brain.llm.reset()
                app.brain.pending = None
                app.bus.push({"type": "history", "chats": app.history.list_chats()})
                after = app.bus.push({"type": "chat_selected", "chat": chat})
            self._json({"ok": True, "chat": chat, "event_after": after})
            return
        if path == "/api/history/delete":
            chat_id = str(body.get("id", ""))
            with app._chat_selection_lock:
                was_current = chat_id == app.history.current
                removed = app.history.delete(chat_id)
                if removed and was_current:
                    app.cancel_turns()
                    app.brain.cancel_model_proposal()
                    app.brain.llm.reset()
                    app.brain.pending = None
                app.bus.push({"type": "history", "chats": app.history.list_chats()})
                if removed and was_current:
                    app.bus.push({"type": "chat_selected", "chat": app.history.get(app.history.current)})
            self._json({"ok": removed})
            return
        if path == "/api/reminders/delete":
            removed = app.reminders.remove(str(body.get("id", "")))
            app.bus.push({"type": "reminders", "reminders": app.reminders.list()})
            self._json({"ok": removed})
            return
        if path == "/api/reminders/clear":
            self._json({"error": "Ask Helpie to clear reminders in chat, then confirm the request."}, 403)
            return
        if path == "/api/reminders":
            text = str(body.get("text", "")).strip()
            minutes = float(body.get("minutes", 0) or 0)
            if not text or minutes <= 0:
                self._json({"error": "text and minutes are required"}, 400)
                return
            item = app.reminders.add_in(minutes * 60, text)
            app.bus.push({"type": "reminders", "reminders": app.reminders.list()})
            self._json({"ok": True, "reminder": item})
            return
        if path == "/api/memory":
            text = str(body.get("text", "")).strip()
            item = memory.add(text)
            if not item:
                self._json({"error": "text is required"}, 400)
                return
            app.brain.llm.memory_text = memory.as_prompt()
            app.bus.push({"type": "memory", "items": memory.list_items()})
            self._json({"ok": True, "item": item, "memory": memory.list_items()})
            return
        if path in ("/api/memory/delete", "/api/memory/clear", "/api/routines/delete"):
            self._json({"error": "This action requires separate confirmation."}, 403)
            return
        if path == "/api/desktop-plans/propose":
            if set(body) != {"request"}:
                self._json({"error": "An application plan request is required."}, 400)
                return
            names = desktop_plan.model_request(body["request"])
            if not names:
                self._json({"error": "Use only reviewed application names in the requested order."}, 400)
                return
            model_client = app.brain.llm
            if not model_client.available:
                self._json({"error": "Configure an AI provider before requesting a proposal."}, 503)
                return
            if (app.desktop_tasks.status()["state"] in {"running", "stopping"}
                    or app.desktop_plan_drafts.has_pending()):
                self._json({"error": "Finish the existing desktop review or task first."}, 409)
                return
            try:
                raw = model_client.propose_desktop_apps(names)
                steps = desktop_plan.model_steps(raw, names)
                if not steps:
                    raise ValueError("Unverified proposal.")
                token, plan = app.desktop_tasks.prepare(app.desktop_plan_drafts, steps, source="model")
            except (ValueError, TypeError, OSError):
                self._json({"error": "The provider could not produce a supported plan."}, 400)
                return
            audit.log("Requested model desktop plan approval", source="action")
            self._json({"token": token, "preview": plan.preview, "source": plan.source,
                        "steps": [{"name": s.name, "target": s.target, "expected": s.expected,
                                   "preview": s.preview} for s in plan.steps],
                        "expires_in_seconds": approval_drafts.APPROVAL_SECONDS})
            return
        if path == "/api/desktop-plans/prepare":
            if set(body) != {"steps"}:
                self._json({"error": "Desktop steps are required."}, 400)
                return
            try:
                token, plan = app.desktop_tasks.prepare(app.desktop_plan_drafts, body.get("steps"), source="direct")
            except ValueError:
                self._json({"error": "Unsupported plan or a desktop task is already running."}, 400)
                return
            audit.log("Requested desktop plan approval", source="action")
            self._json({"token": token, "preview": plan.preview,
                        "steps": [{"name": s.name, "target": s.target, "expected": s.expected,
                                   "preview": s.preview} for s in plan.steps],
                        "expires_in_seconds": approval_drafts.APPROVAL_SECONDS})
            return
        if path == "/api/desktop-plans/cancel":
            token = body.get("token")
            if not isinstance(token, str):
                self._json({"error": "Approval token required."}, 400)
                return
            app.desktop_plan_drafts.cancel(token)
            self._json({"ok": True})
            return
        if path == "/api/desktop-plans/confirm":
            if set(body) != {"token"}:
                self._json({"error": "An approval token is required."}, 400)
                return
            try:
                status = _confirm_desktop_task(app, body["token"])
            except ValueError:
                self._json({"error": "Approval invalid or a task is already running."}, 409)
                return
            except RuntimeError:
                self._json({"error": "The desktop stop control is unavailable."}, 503)
                return
            self._json(status)
            return
        if path == "/api/desktop/stop":
            if set(body) != {"task_id"}:
                self._json({"error": "A task ID is required."}, 400)
                return
            try:
                status = app.desktop_tasks.stop(body["task_id"])
            except ValueError:
                self._json({"error": "Desktop task is no longer active."}, 409)
                return
            # The stop signal has already been set. A display cleanup failure
            # must not prevent the caller from receiving its acknowledgement.
            try:
                app.clear_visual_annotations()
            except Exception:
                pass
            self._json(status)
            return
        if path == "/api/desktop/status":
            if body:
                self._json({"error": "Unexpected status fields."}, 400)
                return
            self._json(app.desktop_tasks.status())
            return
        if path == "/api/action-approval/prepare":
            try:
                token, preview = app.ui_action_drafts.prepare(body.get("action"), body.get("args"))
            except ValueError:
                self._json({"error": "Unsupported or invalid action."}, 400)
                return
            audit.log("Requested data action approval", source="action")
            self._json({"token": token, "preview": preview, "expires_in_seconds": approval_drafts.APPROVAL_SECONDS})
            return
        if path == "/api/windows/review":
            try:
                windows, limited = app.window_selections.refresh()
            except Exception:
                self._json({"error": "Could not inspect open windows."}, 503)
                return
            audit.log("Reviewed open windows", source="action")
            self._json({"windows": windows, "limited": limited})
            return
        if path == "/api/desktop-actions/review":
            try:
                controls = app.desktop_actions.review(body.get("token"))
            except (ValueError, RuntimeError, TimeoutError, OSError):
                self._json({"error": "Could not review controls. List windows again."}, 400)
                return
            audit.log("Reviewed desktop controls", source="action")
            self._json({"controls": controls})
            return
        if path == "/api/desktop-actions/prepare":
            try:
                token, preview = app.desktop_actions.prepare(body.get("token"), body.get("text"))
            except ValueError:
                self._json({"error": "Control or input is invalid or expired."}, 400)
                return
            self._json({"token": token, "preview": preview})
            return
        if path == "/api/desktop-actions/confirm":
            try:
                status = _confirm_desktop_action(app, body.get("token"))
            except RuntimeError:
                self._json({"error": "Could not show the desktop action stop control."}, 503)
                return
            except ValueError:
                self._json({"error": "Approval is invalid, expired or already used."}, 400)
                return
            self._json(status)
            return
        if path == "/api/desktop-actions/indicator-ready":
            mode = app.desktop_indicator_mode
            previous_task_id = app.desktop_indicator_previous_task_id if mode == "task" else None
            app.desktop_indicator_ready.set()
            self._json({"ok": True, "mode": mode, "previous_task_id": previous_task_id})
            return
        if path == "/api/desktop-actions/status":
            self._json(app.desktop_actions.status())
            return
        if path == "/api/desktop-actions/cancel":
            self._json(app.desktop_actions.cancel())
            return
        if path == "/api/windows/inspect":
            token = body.get("token")
            try:
                hwnd = app.window_selections.resolve(token)
                controls = desktop_inspection.inspect_window(hwnd)
                if app.window_selections.resolve(token) != hwnd:
                    raise ValueError("Window changed during inspection.")
            except (ValueError, RuntimeError, TimeoutError, OSError):
                self._json({"error": "Could not inspect that window. List windows again and retry."}, 400)
                return
            audit.log("Inspected window controls", source="action")
            self._json({"controls": controls})
            return
        if path == "/api/action-approval/cancel":
            token = body.get("token")
            if not isinstance(token, str):
                self._json({"error": "Approval token required."}, 400)
                return
            app.ui_action_drafts.cancel(token)
            self._json({"ok": True})
            return
        if path == "/api/action-approval/confirm":
            try:
                proposal = app.ui_action_drafts.consume(body.get("token"))
            except ValueError:
                self._json({"error": "Approval is invalid, cancelled or expired."}, 400)
                return
            result = app.brain._dispatch(proposal.name, proposal.args, confirmed=True)
            if proposal.name == "delete_routine":
                app.bus.push({"type": "routines", "routines": routines.list_routines()})
            self._json({"confirmed": True, "result": result})
            return

        # --- Plugins ---
        if path == "/api/plugins":
            self._json({"plugins": app.plugins.list_plugins()})
            return
        if path == "/api/plugins/discover":
            self._json({"plugins": app.plugins.discover()})
            return
        if path == "/api/plugins/load":
            name = str(body.get("name", "")).strip()
            if not name:
                self._json({"error": "name required"}, 400)
                return
            ok = app.plugins.enable(name)
            self._json({"ok": ok, "plugins": app.plugins.list_plugins()})
            return
        if path == "/api/plugins/unload":
            name = str(body.get("name", "")).strip()
            if not name:
                self._json({"error": "name required"}, 400)
                return
            ok = app.plugins.disable(name)
            self._json({"ok": ok, "plugins": app.plugins.list_plugins()})
            return
        if path == "/api/plugins/reload":
            name = str(body.get("name", "")).strip()
            if not name:
                self._json({"error": "name required"}, 400)
                return
            ok = app.plugins.reload(name)
            self._json({"ok": ok, "plugins": app.plugins.list_plugins()})
            return
        if path == "/api/plugins/settings":
            name = str(body.get("name", "")).strip()
            if not name:
                self._json({"error": "name required"}, 400)
                return
            plugin = app.plugins.get(name)
            if not plugin:
                self._json({"error": "plugin not found"}, 404)
                return
            if body.get("get"):
                secret_keys = {key for key in plugin.manifest.settings_schema if plugins.SECRET_SETTING.search(key)}
                public_settings = {key: value for key, value in plugin.settings.items() if key not in secret_keys}
                configured = {key: bool(plugin.settings.get(key)) for key in secret_keys}
                self._json({"settings": public_settings, "configured": configured,
                            "schema": plugin.manifest.settings_schema})
            else:
                key = str(body.get("key", "")).strip()
                value = body.get("value")
                if not key or key not in plugin.manifest.settings_schema:
                    self._json({"error": "valid setting key required"}, 400)
                    return
                secret = bool(plugins.SECRET_SETTING.search(key))
                if secret and not value:
                    self._json({"ok": True, "unchanged": True})
                    return
                try:
                    plugins.update_plugin_setting(plugin, key, value)
                except RuntimeError as exc:
                    self._json({"error": str(exc)}, 503)
                    return
                self._json({"ok": True})
            return

        # --- Routines ---
        if path == "/api/routines":
            self._json({"routines": routines.list_routines()})
            return
        if path == "/api/routines/templates":
            self._json({"templates": routines.list_templates()})
            return
        if path == "/api/routines/save":
            name = str(body.get("name", "")).strip()
            steps = body.get("steps", [])
            description = str(body.get("description", ""))
            if not name:
                self._json({"error": "name required"}, 400)
                return
            if not steps:
                self._json({"error": "steps required"}, 400)
                return
            ok = routines.save_routine(name, steps, description)
            if ok:
                audit.log("Saved routine", f"{name} · {len(steps)} steps", source="routine")
            self._json({"ok": ok})
            return
        if path == "/api/routines/run":
            name = str(body.get("name", "")).strip()
            params = body.get("params", {}) or {}
            if not name:
                self._json({"error": "name required"}, 400)
                return
            routine = routines.get_routine(name)
            if not routine:
                self._json({"error": "Routine not found."}, 404)
                return
            steps = routine.get("steps", [])
            if not isinstance(steps, list) or not steps or any(
                    not isinstance(step, dict) or step.get("action") not in action_policy.ROUTINE_ALLOWED_ACTIONS
                    for step in steps):
                self._json({"error": "This routine contains actions that must be requested separately. No steps were run."}, 403)
                return
            # Run in background to avoid blocking
            threading.Thread(target=lambda: app.brain._run_routine(name, params), daemon=True).start()
            self._json({"ok": True, "message": f"Running routine '{name}'..."})
            return
        if path == "/api/routines/template":
            name = str(body.get("name", "")).strip()
            template = str(body.get("template", "")).strip()
            if not name or not template:
                self._json({"error": "name and template required"}, 400)
                return
            ok = routines.create_routine_from_template(name, template)
            if ok:
                audit.log("Created routine from template", f"{name} ← {template}", source="routine")
            self._json({"ok": ok})
            return

        if path == "/api/audit/clear":
            self._json({"ok": audit.clear()})
            return

        if path == "/api/mic/test":
            try:
                seconds = float(body.get("seconds", 4) or 4)
            except (TypeError, ValueError):
                seconds = 4.0
            app.bus.push({"type": "mictest", "value": "start"})
            last_push = [0.0]

            def on_level(value: float) -> None:
                now = time.time()
                if now - last_push[0] > 0.07:
                    last_push[0] = now
                    app.bus.push({"type": "miclevel", "value": round(value, 3)})

            result = app.listener.probe(app.cfg.get("mic_index"), seconds, on_level)
            app.bus.push({"type": "micresult", **result})
            self._json(result)
            return
        if path == "/api/update/apply":
            result = updater.apply(str(body.get("url", "")))
            self._json(result)
            return
        if path == "/api/window":
            target = str(body.get("target", ""))
            try:
                import shell

                if target in {"full", "settings", "tiny", "hide-tiny", "desk-chat", "desk-notes", "expand-chat", "hide-chat"}:
                    audit.log("Requested Helpie window", target, source="desktop")
                    self._json({"ok": shell.request(target)})
                else:
                    self._json({"error": "unknown target"}, 400)
            except Exception as exc:
                self._json({"ok": False, "error": str(exc)})
            return
        if path == "/api/quit":
            self._json({"ok": True})
            threading.Timer(0.2, app.shutdown).start()
            return
        self._json({"error": "unknown endpoint"}, 404)


# --------------------------------------------------------------------------- #
#  Boot
# --------------------------------------------------------------------------- #
def free_port(preferred: int = 8765) -> int:
    for port in [preferred] + list(range(8766, 8800)):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            try:
                sock.bind(("127.0.0.1", port))
                return port
            except OSError:
                continue
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def serve(app: App, port: int) -> ThreadingHTTPServer:
    handler = type("BoundHandler", (Handler,), {"app": app})
    httpd = ThreadingHTTPServer(("127.0.0.1", port), handler)
    httpd.daemon_threads = True
    app.server = httpd
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    return httpd
