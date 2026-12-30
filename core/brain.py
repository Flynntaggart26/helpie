"""The brain: fast rule engine first, then the LLM."""
from __future__ import annotations

import datetime as dt
import contextvars
import json
import hashlib
import math
import random
import re
import time
import threading
from contextlib import nullcontext
from pathlib import Path
from types import MappingProxyType
from typing import Callable, Optional
from urllib.parse import urlparse

import actions
import math_teaching
import geometry_steps
import teaching_profile
import focus_question
import viewport_guard
import screen_grounding
import scribble
import action_policy
from plugin_state import PLUGIN_STATE_LOCK
import audit
import documents
import memory
import routines
import shutil
import updater
from llm import Brain as LlmBrain, VisionRequestError, StreamUnavailable, StreamInterrupted

_chat_stream = contextvars.ContextVar("helpie_chat_stream", default=None)


def is_plain_information_request(text: str) -> bool:
    """Recognize explicit requests for a spoken explanation without desktop actions."""
    text = (text or "").strip()
    if len(text) > 500 or re.search(
            r"\[\[|\b(?:and then|then|also|open|close|click|type|delete|save|draw|create|"
            r"launch|switch|run|execute|send|move|write|show|aç|kapat|sil|çiz|çalıştır|sonra|ayrıca)\b", text, re.I):
        return False
    return bool(re.fullmatch(
        r"(?:tell me about|explain|what is|what are|why is|why are|how does|how do)\s+"
        r"[^\n.!?;]+[?.!]?|[^\n.!?;]+\s+(?:nedir|ne demek|nasıl çalışır)[?.!]?|"
        r"(?:bana\s+)?[^\n.!?;]+\s+açıkla[?.!]?", text, re.I))
from dictation import Dictation, REVISION, EXPLICIT_REVISION

# Used by the paper-card route for isolated, declarative model proposals.
SCENE_PROTOCOL = (
    "Create a simple educational schematic 3D illustration of the requested subject using only "
    "declarative primitives. Answer briefly in English, then append [[HELPIE_SCENE]] and JSON. "
    'Example: {"version":1,"schematic":true,"primitives":[{"id":"body","kind":"ellipsoid",'
    '"position":[0,0,0],"scale":[2,1,1],"rotation":[0,0,0],"color":"#547f98"}],'
    '"labels":[{"text":"Body","part":"body","position":[0,1,0]}],'
    '"camera":{"yaw":-0.3,"pitch":0.2,"zoom":1}}. '
    "Kinds are ellipsoid, box, cone, fin, cylinder, torus, pyramid. Scale is half-size, "
    "rotation is XYZ radians. Use unique part IDs and attach each label to a part with a "
    "position on that part. Use at most 64 parts, 16 labels and 4096 mesh vertices. "
    "Positions must be within -10 to 10. Never include code, URLs, files or other fields. "
    "If the subject cannot be represented faithfully, explain briefly without the marker."
)

GREETINGS = [
    "Hey! I'm here. What do you need?",
    "Hi there. Listening.",
    "Hello! What can I do for you?",
]

HELP_TEXT = (
    "I can open and close apps without stealing your focus, set volume and brightness, "
    "search the web, take notes, set reminders, read or write the clipboard, switch windows, "
    "do math, take screenshots, summarise documents, remember things about you, look at your "
    "screen and give you a morning briefing. You can chain commands with 'and then', like "
    "'open Chrome and search for cats'. Ask me anything else too and I will answer."
)

INTRO = (
    "I'm Helpie, your desktop assistant. I listen for your voice, run tasks on this "
    "computer and answer your questions out loud."
)

OPEN_VERBS = ("open", "launch", "start", "run", "aç", "başlat", "çalıştır")
CLOSE_VERBS = ("close", "quit", "kill", "stop", "kapat", "sonlandır")

STRONG_STEP_SEP = re.compile(
    r"\s*,?\s*(?:and then|then|after that|afterwards|sonra|ardından|ondan sonra)\s*", re.I)
WEAK_STEP_SEP = re.compile(r"\s+(and|ve)\s+", re.I)
WEAK_SPLIT_ONLY = re.compile(r"\s+(?:and|ve)\s+", re.I)
ACTION_WORDS = re.compile(
    r"\b(open|close|launch|start|run|search|google|look up|play|pause|resume|next|previous|"
    r"type|write|set|turn|lock|shut|restart|sleep|take|capture|screenshot|remind|timer|alarm|"
    r"add|read|copy|show|switch|focus|summari[sz]e|sum up|remember|forget|calculate|compute|"
    r"weather|brightness|volume|note|clipboard|briefing|read_screen|"
    r"what time|what day|what is the date|saat kaç|hangi gün|"
    r"aç|kapat|başlat|çalıştır|ara|çal|duraklat|yaz|ayarla|kıs|artır|azalt|kilitle|hatırlat|"
    r"not al|oku|kopyala|göster|geç|özetle|unutma|hatırla|hesapla|hava|ses|parlaklık|brifing)\b",
    re.I)
MAX_PLAN_STEPS = 4

FILLERS = re.compile(
    r"\b(helpie|please|just|hey|now|for me|can you|could you|would you|"
    r"lütfen|hemen|şimdi|bana|benim için|bir|acaba)\b", re.I
)

CONFIRM_YES = ("yes", "yeah", "yep", "sure", "do it", "confirm", "ok", "okay",
               "evet", "onayla", "onaylıyorum", "tamam", "doğru")
CONFIRM_NO = ("no", "nope", "cancel", "stop", "never mind", "don't",
              "hayır", "vazgeç", "iptal", "dur", "yok")

VISUAL_REQUEST_RE = re.compile(
    r"^\s*(?:(?:please|hey)\s+|(?:can|could|would|will) you\s+(?:please\s+)?)*"
    r"(?:(?:write|put)\b.{0,80}\bon (?:my |the |this )?(?:screen|display)\b|"
    r"(?:point (?:to|at|out)|show me where|highlight|mark|circle|underline|"
    r"draw (?:an? )?(?:arrow|circle|box|rectangle))\b)|"
    r"^\s*(?:(?:lütfen|lutfen|bana)\s+)*"
    r"(?:(?:[^.!?\n]{0,100}\s+)?(?:işaretle|isaretle|vurgula|daire içine al|daire icine al|"
    r"ok çiz|ok ciz|okla göster|okla goster|altını çiz|altini ciz)"
    r"(?:\s*(?:r misin|r mısın|r musun|r müsün|ır mısın|ir misin|ur musun|ür müsün|"
    r"ar mısın|er misin|abilir misin|ebilir misin|yabilir misin))?[.!?\s]*$|"
    r"(?=[^.!?\n]{0,100}\bekran(?:a|ıma|ima|da|ımda|imda)\b)"
    r"(?:[^.!?\n]{0,100}\s+)?yaz(?:ar mısın|ar misin|abilir misin|abilir misin)?"
    r"(?:\s+ekran(?:a|ıma|ima|da|ımda|imda))?[.!?\s]*$)",
    re.I,
)

GENERATED_VISUAL_RE = re.compile(
    r"^\s*(?:(?:please|hey)\s+|(?:can|could|would|will) you\s+(?:please\s+)?)*"
    r"(?:draw|plot|write|show)\s+(?:(?:an?|the|this|that)\s+)?"
    r"(?:graph|plot|equation|formula|diagram|geometry)\b|"
    r"^\s*(?:(?:lütfen|lutfen|bana|ekrana|ekranıma|ekranima)\s+)*"
    r"(?:[^.!?\n]{0,80}\s+)?(?:grafik(?:i|ini)?|grafiğ(?:i|ini)|grafi(?:gi|gini)|"
    r"denklem(?:i|ini)?|formül(?:ü|ünü)?|diagram(?:ı|ını)?|diyagram(?:ı|ını)?)\s+"
    r"(?:çiz(?:er misin|ebilir misin)?|ciz(?:er misin|ebilir misin)?|"
    r"yaz(?:ar mısın|abilir misin)?)[.!?\s]*$", re.I)

SCREEN_REQUEST_RE = re.compile(
    r"\b(?:ekranımdaki|ekranimdaki|ekrandaki|ekranımdaki)\s+"
    r"[^.!?\n]{1,60}\s+"
    r"(?:çöz|coz|oku|anlat|açıkla|acikla|incele)(?:er misin|ebilir misin)?\b|"
    r"^\s*(?:(?:please|hey|helpie)\s+|(?:can|could|would|will) you\s+(?:please\s+)?)*"
    r"(?:what(?:'s|s| is| are| does| do you see| are you seeing)|explain|describe|read|view|"
    r"look at|analy[sz]e|solve)\b.{0,100}\b(?:on|in|from) (?:my|the|this) (?:screen|display)\b|"
    r"^\s*(?:(?:please|hey|helpie)\s+|(?:can|could|would|will) you\s+(?:please\s+)?)*"
    r"(?:read|view|describe|look at|explain|analy[sz]e) (?:my|the|this) (?:screen|display)"
    r"(?=\s*(?:[.!?]|$|now\b|for me\b))|"
    r"\b(?:ekranda ne var|ekranımda ne var|ekranimda ne var|ekranımda neler var|ekranimda neler var|"
    r"ekranımda ne görüyorsun|ekranimda ne goruyorsun|"
    r"ekranda ne görüyorsun|ekranda ne goruyorsun|"
    r"ekranıma bak|ekranima bak|ekrana bak|ekranı oku|ekrani oku|"
    r"ekranı (?:anlat|incele)|ekrani (?:anlat|incele)|"
    r"ekran(?:da|daki|ımda|ımda ki|ımdaki|imda|imdaki)\b.{0,80}\bne (?:demek|anlama geliyor))\b|"
    + r"(?=[\s\S]*\b(?:screen|display|ekran\w*)\b)(?:" + VISUAL_REQUEST_RE.pattern + r")",
    re.I,
)

_NONCURRENT_SCREEN_RE = re.compile(
    r"\b(?:yesterday|earlier|previously|previous|last (?:time|week|night)|used to|"
    r"what was|what were|what did|i (?:said|asked|told)|you (?:said|asked)|"
    r"don['’]?t|do not|never|not asking|no need|stop looking|"
    r"dün|dun|önceden|oncesi|önceki|geçen|gecen|az önce|daha önce|dedim|demedim|söyledim|soyledim|"
    r"istemiyorum|istemem|bakma|bakmayın)\b", re.I,
)

_SCREEN_TECHNICAL_TOPIC_RE = re.compile(
    r"\b(?:resolution|refresh rate|screen time|display settings|screen settings|"
    r"screen size|display size|screen brightness|display brightness|display driver)\b", re.I,
)


def current_screen_request(text: str) -> bool:
    """Recognize a present, affirmative request to use the visible screen."""
    text = text or ""
    return bool(not _NONCURRENT_SCREEN_RE.search(text)
                and not _SCREEN_TECHNICAL_TOPIC_RE.search(text) and (
        SCREEN_REQUEST_RE.search(text) or re.search(
            r"\b(?:look at|view|read|inspect|analy[sz]e|capture)\s+(?:my|the|this)\s+(?:screen|display)\b",
            text, re.I) or (
            GENERATED_VISUAL_RE.search(text)
            and re.search(r"\b(?:on (?:my|the|this) (?:screen|display)|ekran(?:a|ıma|ima|da|ımda|imda))\b",
                          text, re.I))))

_CONTEXTUAL_VISUAL_TARGET = (
    r"^(?=\s*(?:(?:please|hey)\s+|(?:can|could|would|will) you\s+(?:please\s+)?)*"
    r"(?:highlight|mark|circle|underline|point (?:to|at|out)|show me where)\s+"
    r"(?:(?:the|this|that|my|these|those|a|an)\s+)?"
    r"(?:(?:red|blue|green|yellow|first|second|last|left|right|top|bottom|visible|"
    r"selected|disabled|active)\s+){0,3}(?:button|icon|menu|checkbox|field|tab|link)s?\b)"
    r"|^(?=\s*(?:(?:lütfen|lutfen|bana)\s+)*(?:(?:şu|bu|o|bir)\s+)?"
    r"(?:(?:kırmızı|mavi|yeşil|sarı|ilk|son|sol|sağ|üst|alt)\s+){0,3}"
    r"(?:buton\w*|düğme\w*|dugme\w*|simge\w*|menü\w*|menu\w*|sekme\w*|alanı\w*)"
    r"\s+(?:işaretle|isaretle|vurgula|daire içine al|daire icine al|okla göster|okla goster|altını çiz|altini ciz))"
)

CONTEXTUAL_VISUAL_RE = re.compile(
    r"^(?!.*\b(?:in (?:this|the) (?:sentence|text|paragraph)|bu cümlede|bu metinde)\b)"
    r"(?:" + _CONTEXTUAL_VISUAL_TARGET + r")(?:"
    + VISUAL_REQUEST_RE.pattern + r")", re.I,
)

SCREEN_SOLUTION_RE = re.compile(r"\b(?:çöz\w*|coz\w*|solve\w*)\b", re.I)
COMPANION_PROBLEM_RE = re.compile(
    r"^(?:(?:please|lütfen|lutfen)\s+)?(?:solve (?:this|the visible|the)(?: (?:question|problem|equation))?"
    r"|(?:(?:bu|şu|su) )?(?:soruyu|problemi|denklemi) (?:adım adım |adim adim )?"
    r"(?:çöz|coz|anlat|açıkla|acikla)(?: ve anlat|er misin|ebilir misin)?)[.!?\s]*$", re.I)

VISUAL_RESPONSE_MARKER = "[[HELPIE_VISUAL]]"
GUIDE_START = re.compile(r"\b(?:guide me on (?:my|this) screen|walk me through (?:this|what I see)|where (?:do|should) I click|nereye tıklamalıyım|nereye tıklayayım|ekranda adım adım göster)\b", re.I)
GUIDE_NEXT = re.compile(r"(?:yaptım[, ]+şimdi|sıradaki adım|done[, ]+(?:what(?:'s| is) next|now what)|next step)[?.! ]*", re.I)
GUIDE_END = re.compile(r"(?:rehberliği bitir|bitir|end (?:the )?(?:guide|walkthrough)|stop guiding)[.! ]*", re.I)
DESKTOP_TOUR = re.compile(r"(?:show me around my desktop|masaüstümü tanıt|masaustumu tanit)[?.! ]*", re.I)
TOUR_DETAIL = re.compile(r"(?:tell me more about (?:it|that)|explain that|bunu biraz daha aç|onu anlat)[?.! ]*", re.I)
VISUAL_SCHEMA_VERSION = 1
GRAPH_TOKEN_RE = re.compile(
    r"(?P<space>\s+)|(?P<number>(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?)|"
    r"(?P<name>[A-Za-z]+)|(?P<operator>[+\-*/^()])"
)


def selection_applies(text: str) -> bool:
    """Use an active selection for a contextual or explicit screen request."""
    text = text or ""
    if _NONCURRENT_SCREEN_RE.search(text):
        return False
    contextual_question = re.search(
        r"\b(?:what|why|how|explain|describe|slope|solve|ne|nedir|neden|nasıl|anlat\w*|açıkla\w*|çöz\w*|coz\w*)\b",
        text, re.I)
    deictic = scribble.refers_to_selection(text) or re.search(r"^\s*bu\s+(?:ne|nedir|neden|nasıl)\b", text, re.I)
    return bool((deictic and contextual_question) or current_screen_request(text)
                or COMPANION_PROBLEM_RE.fullmatch((text or "").strip())
                or CONTEXTUAL_VISUAL_RE.search(text or "")
                )


def selection_allowed(text: str) -> bool:
    """A drawn selection supplies context unless the user explicitly declines it."""
    return not bool(_NONCURRENT_SCREEN_RE.search(text or ""))
GRAPH_FUNCTIONS = {
    "sin": math.sin, "cos": math.cos, "tan": math.tan,
    "sqrt": math.sqrt, "abs": abs, "ln": math.log, "log": math.log10,
    "exp": math.exp,
}


class _GraphExpressionParser:
    """Parse a small arithmetic grammar without Python eval or attribute access."""

    def __init__(self, source: str) -> None:
        if not isinstance(source, str) or not source.strip() or len(source) > 96:
            raise ValueError("Graph expression is empty or too long")
        self.tokens: list[tuple[str, str]] = []
        position = 0
        while position < len(source):
            match = GRAPH_TOKEN_RE.match(source, position)
            if not match:
                raise ValueError("Graph expression contains an unsupported character")
            position = match.end()
            kind = match.lastgroup
            if kind != "space":
                self.tokens.append((kind or "", match.group(kind or "")))
                if len(self.tokens) > 64:
                    raise ValueError("Graph expression is too complex")
        self.index = 0
        self.depth = 0

    def _peek(self, value: str | None = None) -> bool:
        if self.index >= len(self.tokens):
            return False
        return value is None or self.tokens[self.index][1] == value

    def _take(self) -> tuple[str, str]:
        if not self._peek():
            raise ValueError("Graph expression ended unexpectedly")
        token = self.tokens[self.index]
        self.index += 1
        return token

    def parse(self) -> tuple:
        tree = self._sum()
        if self.index != len(self.tokens):
            raise ValueError("Graph expression has trailing tokens")
        return tree

    def _sum(self) -> tuple:
        node = self._product()
        while self._peek("+") or self._peek("-"):
            operator = self._take()[1]
            node = (operator, node, self._product())
        return node

    def _product(self) -> tuple:
        node = self._unary()
        while self._peek("*") or self._peek("/"):
            operator = self._take()[1]
            node = (operator, node, self._unary())
        return node

    def _unary(self) -> tuple:
        if self._peek("+") or self._peek("-"):
            operator = self._take()[1]
            return ("unary" + operator, self._unary())
        return self._power()

    def _power(self) -> tuple:
        node = self._primary()
        if self._peek("^"):
            self._take()
            node = ("^", node, self._unary())
        return node

    def _primary(self) -> tuple:
        kind, value = self._take()
        if kind == "number":
            number = float(value)
            if not math.isfinite(number) or abs(number) > 1e6:
                raise ValueError("Graph number is out of range")
            return ("number", number)
        if kind == "name":
            name = value.lower()
            if name == "x":
                return ("x",)
            if name in {"pi", "e"}:
                return ("number", math.pi if name == "pi" else math.e)
            if name not in GRAPH_FUNCTIONS or not self._peek("("):
                raise ValueError("Graph expression uses an unsupported name")
            self._take()
            return self._parenthesized(("function", name))
        if kind == "operator" and value == "(":
            return self._parenthesized()
        raise ValueError("Graph expression expected a number or x")

    def _parenthesized(self, prefix: tuple | None = None) -> tuple:
        self.depth += 1
        if self.depth > 16:
            raise ValueError("Graph expression nesting is too deep")
        try:
            node = self._sum()
            if not self._peek(")"):
                raise ValueError("Graph expression has an unclosed parenthesis")
            self._take()
            return (*prefix, node) if prefix else node
        finally:
            self.depth -= 1


def _eval_graph_expression(node: tuple, x: float) -> float:
    kind = node[0]
    if kind == "number":
        return node[1]
    if kind == "x":
        return x
    if kind == "unary+":
        return _eval_graph_expression(node[1], x)
    if kind == "unary-":
        return -_eval_graph_expression(node[1], x)
    if kind == "function":
        name, child = node[1], node[2]
        argument = _eval_graph_expression(child, x)
        if name == "exp" and not -20 <= argument <= 20:
            raise ValueError("Graph exponent is out of range")
        return GRAPH_FUNCTIONS[name](argument)
    left = _eval_graph_expression(node[1], x)
    right = _eval_graph_expression(node[2], x)
    if kind == "+":
        return left + right
    if kind == "-":
        return left - right
    if kind == "*":
        return left * right
    if kind == "/":
        if right == 0:
            raise ValueError("Graph expression divides by zero")
        return left / right
    if kind == "^":
        if abs(right) > 12:
            raise ValueError("Graph power is out of range")
        return left ** right
    raise ValueError("Graph expression contains an unsupported operation")


def _sample_graph(source: str, *, with_bounds=False):
    """Return a bounded list of normalized polyline segments, or reject the graph."""
    tree = _GraphExpressionParser(source).parse()

    def value_at(x):
        try:
            y = _eval_graph_expression(tree, x)
            if isinstance(y, bool) or not isinstance(y, (int, float)):
                raise ValueError("Graph result is not a real number")
            if abs(y) > 1e6:
                raise ValueError("Graph result is out of range")
            y = float(y)
            if not math.isfinite(y):
                raise ValueError("Graph result is not finite")
            return y
        except (ArithmeticError, OverflowError, TypeError, ValueError):
            return None

    samples: list[tuple[float, float] | None] = []
    for index in range(65):
        x = -5.0 + 10.0 * index / 64
        y = value_at(x)
        samples.append((x, y) if y is not None else None)
    values = [sample[1] for sample in samples if sample is not None]
    if len(values) < 2:
        raise ValueError("Graph expression has too few finite points")
    low, high = min(values), max(values)
    if high - low < 1e-9:
        pad = max(1.0, abs(low) * 0.1)
        low -= pad
        high += pad
    else:
        pad = (high - low) * 0.05
        low -= pad
        high += pad
    span = high - low
    threshold = span * 0.65
    segments: list[list[list[float]]] = []
    current: list[list[float]] = []
    previous_y: float | None = None
    for index, sample in enumerate(samples):
        discontinuity = False
        if sample is not None and previous_y is not None:
            # A pole can have similar values on either side, especially for
            # even powers. Probe the interval before connecting its endpoints.
            midpoint = (samples[index - 1][0] + sample[0]) / 2
            middle_y = value_at(midpoint)
            if middle_y is None:
                discontinuity = True
            else:
                linear_y = (previous_y + sample[1]) / 2
                scale = max(abs(previous_y), abs(sample[1]), abs(middle_y))
                discontinuity = (abs(sample[1] - previous_y) > threshold
                                 or abs(middle_y - linear_y) > max(span * .02, scale * .35))
        if sample is None or discontinuity:
            if len(current) >= 2:
                segments.append(current)
            current = []
        if sample is not None:
            current.append([index / 64, (high - sample[1]) / span])
            previous_y = sample[1]
        else:
            previous_y = None
    if len(current) >= 2:
        segments.append(current)
    if not segments:
        raise ValueError("Graph expression could not be plotted")
    return (segments, [low, high]) if with_bounds else segments


def _parse_geometry(item: dict) -> tuple[list[dict], list[dict]] | None:
    """Validate a small geometry drawing and its references without solving it."""
    raw_objects = item.get("objects")
    raw_constraints = item.get("constraints", [])
    if (not isinstance(raw_objects, list) or not 1 <= len(raw_objects) <= 12
            or not isinstance(raw_constraints, list) or len(raw_constraints) > 8):
        return None

    def coord(value: object) -> Optional[float]:
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            return None
        try:
            number = float(value)
        except OverflowError:
            return None
        return number if math.isfinite(number) and 0 <= number <= 1 else None

    objects: list[dict] = []
    for source in raw_objects:
        if not isinstance(source, dict):
            return None
        kind = source.get("kind")
        label = source.get("label", "")
        if not isinstance(label, str):
            return None
        label = re.sub(r"[\x00-\x1f\x7f]", "", label).strip()[:32]
        if kind == "point" and set(source) <= {"kind", "x", "y", "label"}:
            x, y = coord(source.get("x")), coord(source.get("y"))
            if x is None or y is None:
                return None
            objects.append({"kind": kind, "x": x, "y": y, "label": label})
        elif kind == "segment" and set(source) <= {
                "kind", "x1", "y1", "x2", "y2", "label"}:
            values = {key: coord(source.get(key)) for key in ("x1", "y1", "x2", "y2")}
            if any(value is None for value in values.values()) or (
                    values["x1"] == values["x2"] and values["y1"] == values["y2"]):
                return None
            objects.append({"kind": kind, **values, "label": label})
        elif kind == "circle" and set(source) <= {"kind", "cx", "cy", "radius", "label"}:
            cx, cy, radius = (coord(source.get(key)) for key in ("cx", "cy", "radius"))
            if (cx is None or cy is None or radius is None or radius <= 0
                    or cx - radius < 0 or cx + radius > 1
                    or cy - radius < 0 or cy + radius > 1):
                return None
            objects.append({"kind": kind, "cx": cx, "cy": cy,
                            "radius": radius, "label": label})
        elif kind == "polygon" and set(source) <= {"kind", "points", "label"}:
            raw_points = source.get("points")
            if not isinstance(raw_points, list) or not 3 <= len(raw_points) <= 8:
                return None
            points = []
            for point in raw_points:
                if not isinstance(point, list) or len(point) != 2:
                    return None
                px, py = coord(point[0]), coord(point[1])
                if px is None or py is None:
                    return None
                points.append([px, py])
            objects.append({"kind": kind, "points": points, "label": label})
        else:
            return None

    constraints: list[dict] = []
    for source in raw_constraints:
        if not isinstance(source, dict):
            return None
        kind = source.get("kind")
        if not isinstance(kind, str):
            return None
        refs = source.get("objects")
        expected = 1 if kind in {"horizontal", "vertical"} else 2
        if (kind not in {"horizontal", "vertical", "equal", "perpendicular", "parallel"}
                or set(source) != {"kind", "objects"}
                or not isinstance(refs, list) or len(refs) != expected
                or any(isinstance(ref, bool) or not isinstance(ref, int)
                       or not 0 <= ref < len(objects) or objects[ref]["kind"] != "segment"
                       for ref in refs)
                or len(set(refs)) != len(refs)):
            return None
        constraints.append({"kind": kind, "objects": refs})
    return objects, constraints


def _visual_answer_ambiguous(text: str) -> bool:
    """Recognize an explicit request to disambiguate a visual target."""
    return bool(re.search(
        r"\b(?:which (?:one|equation|question|target) (?:do you mean|should I|would you like)|"
        r"(?:cannot|can['’]?t|couldn['’]?t) (?:tell|determine|identify) which|"
        r"(?:multiple|two|several) (?:identical|matching|possible|plausible) "
        r"(?:targets|equations|questions|items)|"
        r"hangisini (?:kastediyorsun|istiyorsun)|hangi (?:denklem|soru|hedef) "
        r"(?:olduğunu|istiyorsun))\b", text or "", re.I))


def _numeric_screen_answer(text: str) -> bool:
    text = text or ""
    if re.search(r"\d|\b[a-z]\s+(?:equals|is equal to)\s+\w+", text, re.I):
        return True
    # Recognize number phrases from their units, tens and scale words.
    # Compound and arbitrarily large scale phrases share this grammar.
    number_word = re.compile(
        r"^(?:zero|one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|"
        r"(?:thir|four|fif|six|seven|eigh|nine)teen|"
        r"(?:twen|thir|for|fif|six|seven|eigh|nine)ty|hundred|thousand|"
        r"pi|tau|infinity|half|quarter|"
        r"[a-z]+illion|sıfır|sifir|bir|iki|üç|uc|dört|dort|beş|bes|altı|alti|"
        r"yedi|sekiz|dokuz|on|yirmi|otuz|kırk|kirk|elli|altmış|altmis|yetmiş|yetmis|"
        r"seksen|doksan|yüz|yuz|bin|milyon|milyar|trilyon)\b", re.I)
    match = re.search(
        r"\b(?:(?:answer|result|solution)\s+(?:is|equals)|(?:cevap|sonuç|sonuc)"
        r"(?:\s+(?:is|equals))?)\s*[:=]?\s*(?:(?:minus|negative|plus|eksi)\s+)?([^\W\d_]+)",
        text, re.I)
    if match and match.group(1).lower() == "on" and re.search(r"\b(?:answer|result|solution)\b", match.group(), re.I):
        return False
    return bool(match and number_word.match(match.group(1)))


def _parse_visual_response(reply: str) -> tuple[str, list[dict]]:
    """Separate a model's optional visual proposal and accept only bounded shapes."""
    text, marker, raw = (reply or "").partition(VISUAL_RESPONSE_MARKER)
    if not marker:
        return (reply or "").strip(), []
    spoken = text.strip()
    try:
        raw = raw.strip()
        fenced = re.fullmatch(r"```(?:json)?\s*(.*?)\s*```", raw, re.S | re.I)
        payload = json.loads(fenced.group(1) if fenced else raw)
    except (TypeError, ValueError):
        return spoken, []
    if (not isinstance(payload, dict)
            or set(payload) - {"version", "items", "ambiguous"}
            or not {"version", "items"} <= set(payload)
            or isinstance(payload.get("version"), bool)
            or not isinstance(payload.get("version"), int)
            or payload.get("version") != VISUAL_SCHEMA_VERSION):
        return spoken, []
    if ("ambiguous" in payload and type(payload["ambiguous"]) is not bool
            or payload.get("ambiguous") or _visual_answer_ambiguous(spoken)):
        return spoken, []
    items = payload.get("items")
    if not isinstance(items, list) or not 1 <= len(items) <= 3:
        return spoken, []

    def coordinate(value: object) -> Optional[float]:
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            return None
        try:
            number = float(value)
        except OverflowError:
            return None
        return number if math.isfinite(number) and 0.0 <= number <= 1.0 else None

    accepted: list[dict] = []
    callout_numbers: set[int] = set()
    for item in items:
        if not isinstance(item, dict):
            continue
        kind = item.get("kind")
        if not isinstance(kind, str):
            continue
        fields = {
            "pin": {"kind", "x", "y", "label"},
            "callout": {"kind", "x", "y", "number", "label"},
            "rect": {"kind", "x", "y", "width", "height", "label"},
            "arrow": {"kind", "x1", "y1", "x2", "y2", "label"},
            "underline": {"kind", "x1", "y1", "x2", "y2", "label"},
            "equation": {"kind", "x", "y", "text"},
            "graph": {"kind", "x", "y", "width", "height", "expression"},
            "geometry": {"kind", "x", "y", "width", "height", "objects",
                         "constraints"},
        }.get(kind)
        if not fields or set(item) - (fields | {"explanation"}):
            continue
        parsed = {"kind": kind}
        explanation = item.get("explanation", "")
        if not isinstance(explanation, str) or len(explanation) > 160:
            continue
        explanation = explanation.strip()
        if explanation and (any(ord(c) < 32 for c in explanation) or explanation not in spoken):
            continue
        if explanation:
            parsed["explanation"] = explanation
        if kind == "equation":
            text_value = item.get("text")
            if not isinstance(text_value, str):
                continue
            text_value = re.sub(r"[\x00-\x1f\x7f]", "", text_value).strip()[:120]
            if not text_value:
                continue
            parsed["text"] = text_value
        elif kind == "graph":
            expression = item.get("expression")
            if not isinstance(expression, str):
                continue
            expression = expression.strip()
            try:
                segments, bounds = _sample_graph(expression, with_bounds=True)
            except (ArithmeticError, OverflowError, ValueError):
                continue
            parsed["expression"] = expression[:96]
            parsed["segments"] = segments
            parsed["y_range"] = bounds
        elif kind == "geometry":
            geometry = _parse_geometry(item)
            if geometry is None:
                continue
            parsed["objects"], parsed["constraints"] = geometry
        else:
            label = item.get("label", "")
            if not isinstance(label, str):
                continue
            parsed["label"] = re.sub(r"[\x00-\x1f\x7f]", "", label).strip()[:60]
        if kind == "callout":
            number = item.get("number")
            if isinstance(number, bool) or not isinstance(number, int) or not 1 <= number <= 3:
                continue
            parsed["number"] = number
        keys = (("x", "y") if kind in {"pin", "callout", "equation"} else
                ("x", "y", "width", "height") if kind in {"rect", "graph", "geometry"} else
                ("x1", "y1", "x2", "y2"))
        values = {key: coordinate(item.get(key)) for key in keys}
        if any(value is None for value in values.values()):
            continue
        parsed.update(values)
        if kind in {"rect", "graph", "geometry"} and (
                parsed["width"] <= 0 or parsed["height"] <= 0
                or parsed["x"] + parsed["width"] > 1
                or parsed["y"] + parsed["height"] > 1):
            continue
        if kind in {"arrow", "underline"} and (parsed["x1"] == parsed["x2"]
                                and parsed["y1"] == parsed["y2"]):
            continue
        if kind == "underline" and (abs(parsed["y1"] - parsed["y2"]) > .015
                                     or abs(parsed["x1"] - parsed["x2"]) < .01):
            continue
        if kind == "callout":
            if parsed["number"] in callout_numbers:
                continue
            callout_numbers.add(parsed["number"])
        accepted.append(parsed)
    return spoken, accepted


def _align_equation_underline(image: bytes, items: list[dict]) -> None:
    """Tighten approximate horizontal marks over text on a uniform background."""
    from io import BytesIO
    from PIL import Image
    lines = [i for i in items if i["kind"] == "underline" and i["y1"] == i["y2"]]
    if not lines or not any(i["kind"] == "equation" for i in items):
        return
    try:
        with Image.open(BytesIO(image)) as frame:
            w, h = frame.size
            if w * h > 16 * 1024 * 1024:
                return
            for line in lines:
                x1, x2 = sorted(round(line[k] * w) for k in ("x1", "x2"))
                y = min(h - 1, round(line["y1"] * h))
                top = max(0, y - min(40, round(h * .07)))
                if x2 - x1 < 12 or y <= top:
                    continue
                bottom = min(h, y + 1 + min(24, round(h * .04)))
                strip = frame.crop((x1, top, x2, bottom)).convert("L")
                for baseline in range(y - top, strip.height):
                    row = strip.crop((0, baseline, strip.width, baseline + 1))
                    low, high = row.getextrema()
                    if high - low <= 12:
                        break
                else:
                    continue
                strip = strip.crop((0, 0, strip.width, baseline + 1))
                ink = strip.point(lambda p: 255 if abs(p - low) > 60 else 0)
                box = ink.getbbox()
                if box and box[2]-box[0] >= strip.width * .55 and box[3]-box[1] >= 4:
                    line["y1"] = line["y2"] = min(h - 1, top + box[3] + 2) / h
    except (OSError, ValueError, Image.DecompressionBombError):
        return


def _norm(text: str) -> str:
    t = (text or "").lower().strip()
    t = t.replace("’", "'").replace("`", "'").replace("´", "'")
    return re.sub(r"\s+", " ", t)


def _clean_query(text: str) -> str:
    q = text
    q = re.sub(r"^(search|look up|find|google)\s+", "", q)
    q = re.sub(r"^(on |in )?(the )?(web|internet|google|youtube)\s+(for\s+)?", "", q)
    q = re.sub(r"\b(the web|the internet|internette|you ?tube'?da)\b", " ", q)
    q = re.sub(r"\b(com|net|org|from|please|for me|lütfen|bana|bir)\b", " ", q)
    q = re.sub(r"\b(search|look up|find|ara|araştır|bul|bak|bilgi ver|tell me)\b", " ", q)
    q = re.sub(r"\b(about|hakkında|ile ilgili)\b", " ", q)
    return re.sub(r"\s+", " ", q).strip(" ?!.,'\"")


WEEKDAY_NAMES = {
    "monday": 0, "tuesday": 1, "wednesday": 2, "thursday": 3,
    "friday": 4, "saturday": 5, "sunday": 6,
    "pazartesi": 0, "salı": 1, "sali": 1, "çarşamba": 2, "carsamba": 2,
    "perşembe": 3, "persembe": 3, "cuma": 4, "cumartesi": 5, "pazar": 6,
}


def _parse_repeat(text: str) -> Optional[tuple[str, int, int, Optional[int], int]]:
    """Find a repeating reminder schedule: (repeat, hour, minute, weekday, end)."""
    schedule: Optional[str] = None
    weekday: Optional[int] = None
    if re.search(r"\b(every\s+day|daily|each day|her\s+g[üu]n)\b", text):
        schedule = "daily"
    elif re.search(r"\b(every\s+weekday|weekdays|hafta\s+i[çc]i|her\s+hafta\s+i[çc]i)\b", text):
        schedule = "weekdays"
    else:
        match = re.search(r"\bevery\s+([a-zçğıöşü]+)\b|her\s+([a-zçğıöşü]+)\b", text)
        if match:
            name = (match.group(1) or match.group(2) or "").lower()
            if name in WEEKDAY_NAMES:
                schedule = "weekly"
                weekday = WEEKDAY_NAMES[name]
    if not schedule:
        return None

    clock = re.search(r"(?:\bat|\bsaat)\s*(\d{1,2})(?:[:.](\d{2}))?\s*(am|pm)?", text)
    if not clock:
        clock = re.search(r"\b(\d{1,2}):(\d{2})\b", text)
    if not clock:
        return None
    hour = int(clock.group(1))
    minute = int(clock.group(2) or 0)
    suffix = (clock.group(3) or "").lower()
    if suffix == "pm" and hour < 12:
        hour += 12
    if suffix == "am" and hour == 12:
        hour = 0
    if not (0 <= hour <= 23 and 0 <= minute <= 59):
        return None
    return schedule, hour, minute, weekday, clock.end()


def _next_due(hour: int, minute: int, repeat: str, weekday: Optional[int] = None) -> dt.datetime:
    now = dt.datetime.now().replace(second=0, microsecond=0)
    target = now.replace(hour=hour, minute=minute)
    if target <= now:
        target += dt.timedelta(days=1)
    if repeat == "weekdays":
        while target.weekday() >= 5:
            target += dt.timedelta(days=1)
    elif repeat == "weekly" and weekday is not None:
        while target.weekday() != weekday:
            target += dt.timedelta(days=1)
    return target


def _reminder_label(text: str, start: int) -> str:
    tail = text[start:].strip(" ,.'\"")
    tail = re.sub(r"^'?d[ae]\b\s*", "", tail)
    tail = re.sub(r"^(to|that i (?:should|need to|have to)|i should|i need to|için|ki)\s+", "", tail)
    tail = re.sub(r"\b(remind me|reminder|hatırlatır mısın|hatırlat|kur|set)\b", " ", tail)
    tail = re.sub(r"(may[ıi]|meyi|mam[ıi]|memi)\s*$", "", tail)
    tail = re.sub(r"\s+", " ", tail).strip(" .,'\u2019")
    return tail or "your reminder"


def _parse_clock(text: str) -> Optional[tuple[dt.datetime, int]]:
    """One-off 'at 18:30' style time. Returns (due, end position)."""
    match = re.search(r"(?:\bat|\bsaat)\s*(\d{1,2})(?:[:.](\d{2}))?\s*(am|pm)?", text)
    if not match:
        return None
    hour = int(match.group(1))
    minute = int(match.group(2) or 0)
    suffix = (match.group(3) or "").lower()
    if suffix == "pm" and hour < 12:
        hour += 12
    if suffix == "am" and hour == 12:
        hour = 0
    if not (0 <= hour <= 23 and 0 <= minute <= 59):
        return None
    return _next_due(hour, minute, "none"), match.end()


class Brain:
    """Understands text, performs the action, returns something to say."""

    def __init__(
        self,
        cfg: dict,
        on_speak: Optional[Callable[[str], None]] = None,
        on_quit: Optional[Callable[[], None]] = None,
        on_event: Optional[Callable[[dict], None]] = None,
    ) -> None:
        self.cfg = cfg
        self.on_speak = on_speak or (lambda _text: None)
        self.on_quit = on_quit or (lambda: None)
        self.on_event = on_event or (lambda _event: None)
        self.llm = LlmBrain(cfg.get("api_key", ""), cfg.get("provider", "gemini"), cfg.get("model", ""))
        self.llm.configure(cfg)
        self.llm.memory_text = memory.as_prompt()
        self.pending: Optional[tuple[str, dict]] = None
        self._model_proposal: Optional[tuple[action_policy.ProposedAction, float]] = None
        self._model_proposal_lock = threading.Lock()
        self._model_proposal_generation = 0
        self._model_proposal_chat = None
        self._model_proposal_connection = None
        self._browser_results = None
        self._browser_search_id = 0
        self._in_plan = False
        self._screen_capture_allowed = contextvars.ContextVar(
            "helpie_screen_capture_allowed", default=True,
        )
        self._screen_capture_source = contextvars.ContextVar(
            "helpie_screen_capture_source", default="chat",
        )
        self._guide = None
        self.dictation = Dictation()
        self._guide_lock = threading.RLock()
        self._explicit_screen_request = contextvars.ContextVar(
            "helpie_explicit_screen_request", default=False,
        )
        self._screen_selection = contextvars.ContextVar("helpie_screen_selection", default=None)
        self._turn_cancel = contextvars.ContextVar("helpie_turn_cancel", default=None)
        self._focus_lock = threading.Lock()
        self._focus_generation = 0
        self._focus_pending = None
        self._focus_turn = contextvars.ContextVar("helpie_focus_turn", default=None)

    def refresh(self, cfg: dict) -> None:
        self.cfg = cfg
        self.llm.configure(cfg)
        self.llm.memory_text = memory.as_prompt()

    def _refresh_memory(self) -> None:
        self.llm.memory_text = memory.as_prompt()
        self.on_event({"type": "memory", "items": memory.list_items()})

    # ------------------------------------------------------------------ #
    def _resolve_folder(self, text: str) -> Optional[Path]:
        t = text.lower()
        mapping = {
            "desktop": Path.home() / "Desktop",
            "downloads": Path.home() / "Downloads",
            "documents": Path.home() / "Documents",
            "pictures": Path.home() / "Pictures",
            "music": Path.home() / "Music",
            "videos": Path.home() / "Videos",
            "masaüstü": Path.home() / "Desktop",
            "indirilenler": Path.home() / "Downloads",
            "belgeler": Path.home() / "Documents",
            "resimler": Path.home() / "Pictures",
            "müzik": Path.home() / "Music",
            "videolar": Path.home() / "Videos",
        }
        for key, path in mapping.items():
            if key in t:
                return path
        return None

    def _format_organize_result(self, result: dict, dry: bool) -> str:
        if "error" in result:
            return result["error"]
        prefix = "Preview: " if dry else ""
        if result["moved"] == 0:
            return f"{prefix}Nothing to organize in {Path(result['folder']).name}."
        lines = [f"{prefix}Organized {result['moved']} file(s) in {Path(result['folder']).name} by {result['by']}."]
        if dry:
            lines.append("No files were moved.")
        if result["errors"]:
            lines.append(f"  {result['errors']} error(s).")
        return " ".join(lines)

    def _format_organize_all_result(self, results: list[dict], dry: bool) -> str:
        prefix = "Preview: " if dry else ""
        total = sum(r.get("moved", 0) for r in results if "error" not in r)
        if total == 0:
            return f"{prefix}Nothing to organize."
        parts = [f"{prefix}Organized {total} file(s) across {len(results)} folder(s)."]
        if dry:
            parts.append("No files were moved.")
        for r in results:
            if "error" not in r and r.get("moved", 0):
                parts.append(f"  {Path(r['folder']).name}: {r['moved']} file(s)")
        return " ".join(parts)

    def _format_duplicate_result(self, result: dict, dry: bool) -> str:
        if "error" in result:
            return result["error"]
        prefix = "Preview: " if dry else ""
        if result["groups"] == 0:
            return f"{prefix}No duplicate files found in {Path(result['folder']).name}."
        if result["removed"] == 0:
            return f"{prefix}Found {result['groups']} duplicate group(s) but removed none."
        freed_mb = result["freed_bytes"] / (1024 * 1024)
        if dry:
            details = "\n".join(result.get("details", [])[:10])
            if len(result.get("details", [])) > 10:
                details += "\nShowing the first 10 results."
            return (f"Preview: Found {result['removed']} duplicate file(s) in {result['folder']} "
                    f"({freed_mb:.1f} MB). No files were deleted.\n{details}")
        return f"{prefix}Removed {result['removed']} duplicate file(s), freed {freed_mb:.1f} MB in {Path(result['folder']).name}."

    def _format_empty_folder_result(self, result: dict, dry: bool) -> str:
        if "error" in result:
            return result["error"]
        prefix = "Preview: " if dry else ""
        if result["removed"] == 0:
            return f"{prefix}No empty folders found in {Path(result['folder']).name}."
        if dry:
            details = "\n".join(result.get("details", [])[:10])
            if len(result.get("details", [])) > 10:
                details += "\nShowing the first 10 results."
            return f"Preview: Found {result['removed']} empty folder(s) in {result['folder']}. No folders were deleted.\n{details}"
        return f"{prefix}Removed {result['removed']} empty folder(s) in {Path(result['folder']).name}."

    # ------------------------------------------------------------------ #
    @staticmethod
    def _split_plan(text: str) -> list[str]:
        """Split 'open chrome and search for cats' into safe, actionable steps."""
        text = (text or "").strip()
        if not text or len(text) > 260:
            return [text] if text else []

        steps: list[str] = []
        for chunk in STRONG_STEP_SEP.split(text):
            chunk = chunk.strip(" ,.;")
            if not chunk:
                continue

            # "open chrome and spotify" -> ["open chrome", "open spotify"]
            match = re.match(r"(?i)^(open|launch|start|run|aç|başlat|çalıştır)\s+(.+)$", chunk)
            if match and WEAK_SPLIT_ONLY.search(match.group(2)):
                names = [n.strip(" ,.;") for n in WEAK_SPLIT_ONLY.split(match.group(2))]
                if len(names) > 1 and all(
                        0 < len(name.split()) <= 3 and not ACTION_WORDS.search(name)
                        for name in names):
                    steps.extend(f"{match.group(1)} {name}" for name in names)
                    continue

            tokens = WEAK_STEP_SEP.split(chunk)
            merged: list[str] = [tokens[0].strip(" ,.;")] if tokens[0].strip(" ,.;") else []
            for index in range(1, len(tokens), 2):
                separator = tokens[index].lower()
                piece = tokens[index + 1].strip(" ,.;") if index + 1 < len(tokens) else ""
                if not piece:
                    continue
                if merged and not ACTION_WORDS.search(piece):
                    merged[-1] = f"{merged[-1]} {separator} {piece}"
                else:
                    merged.append(piece)
            steps.extend(merged)

        steps = [step for step in steps if step]
        if len(steps) < 2:
            return [text]
        if sum(1 for step in steps if ACTION_WORDS.search(step)) < 2:
            return [text]
        return steps[:MAX_PLAN_STEPS]

    def _run_plan(self, steps: list[str]) -> str:
        return "Please request one action at a time. Multi-step execution is unavailable until each action can be reviewed."

    # ------------------------------------------------------------------ #
    def clear_focus_question(self):
        with self._focus_lock:
            self._focus_generation += 1
            self._focus_pending = None

    def _resolve_focus(self, pending, index, source, allowed, cancel_event, generation):
        if (not allowed or source != pending["source"] or time.monotonic() > pending["expires"]
                or (cancel_event and cancel_event.is_set())
                or not self.cfg.get("screen_context_consent")
                or (source == "companion" and not self.cfg.get("companion_live_view_consent"))):
            return "The selection expired or screen access is off. Please ask again."
        if not 1 <= index <= len(pending["candidates"]):
            return "That question number is unavailable. Please select the area again."
        window, display, viewport = pending["window"], pending["display"], pending["viewport"]
        if (source == "companion" and (
                not actions.selected_region_is_owned(window, pending["selection"]["region"])
                or actions.selected_window_primary_display(window) != display
                or viewport_guard.stamp(window) != viewport
                or not 0 <= int(time.time() * 1000) - pending["frame_info"]["captured_at_ms"]
                <= screen_grounding.MAX_TURN_AGE_MS)):
            return "The selected area changed. Please select it again."
        selected = pending["candidates"][index - 1]
        geometry = geometry_steps.solve_lesson(selected["text"])
        lesson = geometry[0] if geometry else math_teaching.solve_focused([selected["text"]], True)
        if not lesson:
            return "I could not verify that expression. Please type the complete expression."
        lesson = teaching_profile.present(lesson, self.cfg.get("teaching_v1"))
        # Never retain a frame between turns. A mark requires the original
        # window, display and viewport to still agree with the verified frame.
        if (generation != self._focus_generation or (cancel_event and cancel_event.is_set())
                or not self.cfg.get("screen_context_consent")
                or (source == "companion" and not self.cfg.get("companion_live_view_consent"))):
            return "Screen request cancelled."
        items = []
        if (source == "companion" and actions.selected_region_is_owned(window, pending["selection"]["region"])
                and actions.selected_window_primary_display(window) == display
                and viewport_guard.stamp(window) == viewport
                and 0 <= int(time.time() * 1000) - pending["frame_info"]["captured_at_ms"]
                <= screen_grounding.MAX_TURN_AGE_MS
                and not (cancel_event and cancel_event.is_set())
                and self.cfg.get("screen_context_consent") and self.cfg.get("companion_live_view_consent")):
            stamps = (screen_grounding.projection_stamp(display, viewport),
                      screen_grounding.projection_stamp(actions.selected_window_primary_display(window),
                                                        viewport_guard.stamp(window)))
            items = scribble.map_items([self._focus_underline(selected["box"])],
                                       dict(pending["selection"], projection_stamps=stamps))
        if source == "companion" and not items:
            return "The selected area changed. Please select it again."
        # Window and viewport checks can block. Serialize the final generation
        # check and both publications with cancellation and new-turn updates.
        with self._focus_lock:
            if (generation != self._focus_generation or (cancel_event and cancel_event.is_set())
                    or not self.cfg.get("screen_context_consent")
                    or (source == "companion" and not self.cfg.get("companion_live_view_consent"))):
                return "Screen request cancelled."
            if items:
                self.on_event({"type": "visual_annotations", "_viewport": viewport,
                               "_frame_info": pending["frame_info"],
                               "_selection": pending["selection"], "_cancel_event": cancel_event,
                               "items": items, "duration_ms": 12000})
            self.on_event({"type": "math_lesson", "lesson": lesson})
        audit.log("Selected a screen question", source="screen")
        return math_teaching.lesson_text(lesson)

    @staticmethod
    def _focus_underline(box):
        left, _, right, bottom = box
        return {"kind": "underline", "x1": left, "y1": bottom, "x2": right, "y2": bottom}

    def handle(self, text: str, allow_screen_capture: bool = True,
               source: str = "chat", cancel_event: Optional[threading.Event] = None,
               selection=None, lesson_context=None, thread=None, stream_callback=None) -> str:
        with self._focus_lock:
            self._focus_generation += 1
            generation = self._focus_generation
            pending, self._focus_pending = self._focus_pending, None
        if selection and selection.get("status") != "selected":
            return "I could not verify one closed selection. Hold Ctrl+Alt+Space and trace around one target, then ask again."
        choice = focus_question.choice_number(text)
        if pending and choice and not selection:
            return self._resolve_focus(pending, choice, source, allow_screen_capture, cancel_event, generation)
        focus_token = self._focus_turn.set(generation)
        selection_token = self._screen_selection.set(selection if source == "companion" else None)
        token = self._screen_capture_allowed.set(bool(allow_screen_capture))
        cancel_token = self._turn_cancel.set(cancel_event if cancel_event is not None else self._turn_cancel.get())
        source_token = self._screen_capture_source.set(source)
        explicit_token = self._explicit_screen_request.set(
            bool(not _NONCURRENT_SCREEN_RE.search(text) and (
                 (selection and source == "companion") or current_screen_request(text)
                 or (source == "companion" and (CONTEXTUAL_VISUAL_RE.search(text)
                                                 or COMPANION_PROBLEM_RE.fullmatch(text.strip()))))))
        stream_token = _chat_stream.set(stream_callback if source == "chat" and not lesson_context else None)
        try:
            if source == "companion":
                guided = self._guide_request(text.strip())
                if guided is not None:
                    return guided
            with self.llm.using_thread(thread) if thread else nullcontext():
                if lesson_context:
                    # Revisit requests use selected text without desktop actions.
                    if self.llm.available:
                        reply = self.llm.chat(text, lesson_context=lesson_context)
                        if reply:
                            cleaned, _ = self._extract_action(reply)
                            if cleaned:
                                return cleaned
                    return lesson_context[0]["text"]
                return self._handle(text)
        finally:
            _chat_stream.reset(stream_token)
            self._focus_turn.reset(focus_token)
            self._screen_selection.reset(selection_token)
            self._turn_cancel.reset(cancel_token)
            self._explicit_screen_request.reset(explicit_token)
            self._screen_capture_source.reset(source_token)
            self._screen_capture_allowed.reset(token)

    def cancel_model_proposal(self) -> None:
        self.clear_focus_question()
        with self._guide_lock:
            self._guide = None
        with self._model_proposal_lock:
            had_proposal = self._model_proposal is not None
            self._model_proposal = None
            self._model_proposal_chat = None
            self._model_proposal_connection = None
            self._model_proposal_generation += 1
            self._browser_results = None
        if had_proposal:
            audit.log("Pending action cancelled", source="action")

    def can_continue_guide(self) -> bool:
        with self._guide_lock:
            return bool(self._guide and self._guide[1] and time.monotonic() < self._guide[2])

    def _guide_request(self, text: str) -> Optional[str]:
        with self._guide_lock:
            current = self._guide
            if current and time.monotonic() >= current[2]:
                current = self._guide = None
            if current and GUIDE_END.fullmatch(text):
                self._guide = None
                self.on_event({"type": "visual_annotations", "items": [], "duration_ms": 0})
                return "Walkthrough ended."
            if GUIDE_START.search(text) or DESKTOP_TOUR.fullmatch(text):
                if not (self._screen_capture_allowed.get() and self.cfg.get("screen_context_consent")
                        and self.cfg.get("companion_live_view_consent")):
                    self._guide = None
                    return "Enable screen access and companion live view in Settings to start a walkthrough."
                goal, previous = text[:500], ""
                window = actions.foreground_window_identity()
                if not window:
                    self._guide = None
                    return "Bring the window you want help with to the front and ask again."
            elif current and (GUIDE_NEXT.fullmatch(text) or
                              (DESKTOP_TOUR.fullmatch(current[0]) and TOUR_DETAIL.fullmatch(text))):
                goal, previous, _, window = current
            else:
                return None
            turn = (goal, previous, time.monotonic() + 180, window)
            self._guide = turn
            self.on_event({"type": "visual_annotations", "items": [], "duration_ms": 0})
            if actions.foreground_window_identity() != window:
                return "Return to the walkthrough window and ask for the next step."
        token = self._explicit_screen_request.set(True)
        try:
            prompt = (f"Walkthrough goal: {goal}\nPrevious instruction: {previous}\n"
                      "Use this new frame. Explain only the next visible step and point to its target. "
                      "If the expected window or target is missing, ask the user to show it. "
                      "If the goal is complete, say so.")
            if DESKTOP_TOUR.fullmatch(goal):
                prompt = ("Explain this desktop using one concrete visible detail. Use a natural comparison "
                          "only if supported by the image. Highlight that object or a clearly related group "
                          "with one translucent rectangle. Use only labels you can actually read. "
                          "If the wallpaper is hidden, choose something visible instead.")
                if previous:
                    prompt += (f"\nPrevious explanation: {previous}\nFollow-up: {text}\n"
                               "Build on the same subject with one new illustrated detail. "
                               "Distinguish your explanation from what is actually visible.")
            answer = self._describe_screen(prompt, guide_turn=turn)
        finally:
            self._explicit_screen_request.reset(token)
        if self._turn_cancel.get() and self._turn_cancel.get().is_set():
            return "Screen request cancelled."
        with self._guide_lock:
            if self._guide is not turn:
                return "Walkthrough cancelled."
            if actions.foreground_window_identity() != window:
                return "Return to the walkthrough window and ask for the next step."
            self._guide = (goal, answer[:600], time.monotonic() + 180, window)
        if not previous:
            answer += " Say ‘next step’ or ‘yaptım, şimdi?’ to check a new screen frame, or ‘bitir’ to end."
        return answer

    def _handle(self, text: str) -> str:
        with self._model_proposal_lock:
            proposal_generation = self._model_proposal_generation
        raw = (text or "").strip()
        source = self._screen_capture_source.get()
        if ((source in {"chat", "companion"} and EXPLICIT_REVISION.fullmatch(raw))
                or (source == "companion" and REVISION.fullmatch(raw)
                    and self.dictation.has_active_field())):
            return self.dictation.revise(raw, self.llm, self._turn_cancel.get())
        if not raw:
            return "I didn't hear anything. Try again?"
        t = _norm(raw)
        alt = re.sub(r"\s+", " ", FILLERS.sub(" ", t)).strip()

        if self._screen_capture_source.get() == "companion" and re.fullmatch(
                r"(?:open (?:the |my )?notebook|(?:not defterini|not defteri) aç)[.!?]*", t):
            import shell
            opened = shell.request("desk-notes")
            audit.log("Opened desktop notebook", ok=opened, source="desktop")
            return "Your notebook is open." if opened else "I could not open the notebook window."

        with self._model_proposal_lock:
            pending_proposal = self._model_proposal
            proposal_chat = self._model_proposal_chat
            proposal_connection = self._model_proposal_connection
            if pending_proposal and (time.monotonic() >= pending_proposal[1]
                                     or action_policy.confirmation(t) is not None):
                self._model_proposal = None
                self._model_proposal_chat = None
                self._model_proposal_connection = None
        if pending_proposal:
            proposal, deadline = pending_proposal
            if time.monotonic() >= deadline:
                audit.log("Pending action approval expired", ok=False, source="action")
                return "That action request expired. Please ask again."
            decision = action_policy.confirmation(t)
            if decision == "no":
                audit.log("Pending action cancelled", source="action")
                return "Okay, cancelled."
            if decision == "yes":
                if proposal_chat is not None and proposal_chat != getattr(
                        getattr(getattr(self, "_app", None), "history", None), "current", None):
                    return "That action belongs to another chat. Please request it again."
                if proposal_connection is not None and not self._connected_source_current(proposal_connection):
                    return "That connection changed. Search again before opening a result."
                audit.log("Pending action approved", source="action")
                cancel_event = self._turn_cancel.get()
                with self._model_proposal_lock:
                    cancelled = proposal_generation != self._model_proposal_generation
                if cancelled or (cancel_event and cancel_event.is_set()):
                    audit.log("Approved action cancelled before execution", source="action")
                    return "The action request was cancelled."
                if proposal_connection is not None:
                    # Keep connection changes serialized with the browser launch.
                    with PLUGIN_STATE_LOCK, self._model_proposal_lock:
                        if (proposal_generation != self._model_proposal_generation
                                or (cancel_event and cancel_event.is_set())):
                            return "The action request was cancelled."
                        if proposal_chat != getattr(getattr(getattr(self, "_app", None), "history", None), "current", None):
                            return "That action belongs to another chat. Please request it again."
                        if not self._connected_source_current(proposal_connection):
                            return "That connection changed. Search again before opening a result."
                        return self._dispatch(proposal.name, proposal.args, confirmed=True)
                if proposal.risk in {"destructive", "device_control", "external_communication", "sensitive_local_data", "application_close"}:
                    return self._dispatch(proposal.name, proposal.args, confirmed=True)
                return self._dispatch(proposal.name, proposal.args)
            return f"Please say yes or no. Proposed action: {proposal.preview}."

        if self.pending:
            pending, self.pending = self.pending, None
            if action_policy.confirmation(t) == "yes":
                return self._dispatch(*pending, confirmed=True)
            if action_policy.confirmation(t) == "no":
                return "Okay, cancelled."
            self.pending = pending
            return "I need a yes or a no to continue."

        browser_reply = self._connected_browser_request(raw, proposal_generation)
        if browser_reply is not None:
            return browser_reply

        # Never let a file-removal request fall through to the model and sound
        # like it succeeded while the action-bound recycle flow is unavailable.
        file_term = r"(?:files?|folders?|dosya\w*|klasör\w*|klasor\w*)"
        removal = r"(?:delete|remove|erase|sil|silin|kaldır|kaldir)"
        if (re.search(rf"\b(?:list|show|which|what)\b.{{0,100}}\b{file_term}\b.{{0,100}}\b(?:deleted|removed|recycled)\b", t)
                or re.search(rf"\b(?:list|show|which|what)\b.{{0,100}}\b(?:deleted|removed|recycled)\b.{{0,100}}\b{file_term}\b", t)
                or re.search(r"\bsil(?:inen|diğin|digin|diğim|digim)\w*\b.{0,100}\bdosya\w*\b", t)):
            audit.log("Viewed Recycle Bin activity", source="files")
            broker = getattr(getattr(self, "_app", None), "recycle_broker", None)
            if broker is None or not broker.available():
                return "Recycle Bin moves are not available yet. There are no completed Helpie moves to list."
            items = broker.recent()
            if not items:
                return "There are no completed Helpie Recycle Bin moves in this session."
            import recycle_broker
            return "Moved to the Recycle Bin during this session:\n" + "\n".join(
                f"- {recycle_broker.safe_display_path(item)}" for item in items)
        if (re.search(rf"\b{removal}\b.{{0,160}}\b{file_term}\b", t)
                or re.search(rf"\b{file_term}\b.{{0,160}}\b{removal}\b", t)):
            audit.log("File removal request not executed", ok=False, source="files")
            return ("I haven't moved or deleted any files. Moving files to the Recycle Bin "
                    "is not available yet. You can review files in Commands → Review files.")

        # Keep an explicit Helpie update request inside the trusted updater.
        # Otherwise it can fall through to the general assistant and be
        # misinterpreted as a filesystem or app-launch command.
        if re.search(
            r"\b(?:install|apply)\s+(?:(?:the|a)\s+)?(?:(?:new|latest)\s+)?"
            r"(?:helpie\s+)?update\b|\bupdate\s+helpie\b|"
            r"\bhelpie(?:'s)?\s+update\b|"
            r"\b(?:helpie(?:'yi|yi)?\s+güncelle|(?:yeni\s+)?güncellemeyi\s+(?:yükle|kur))\b",
            t,
        ):
            release = updater.check()
            if not release.get("available"):
                if release.get("error"):
                    audit.log("Checked Helpie update", ok=False)
                    return f"I could not check for updates. {release['error']}"
                audit.log("Checked Helpie update", ok=True)
                version = release.get("current") or updater.current_version()
                return f"Helpie {version} is already up to date."
            result = updater.apply(str(release.get("url", "")), release=release)
            return str(result.get("message", "The update could not be started."))

        if not self._in_plan:
            # Don't split routine commands into plans
            if not re.search(r"\b(save routine|create routine|new routine|run routine|execute routine|delete routine|remove routine)\b", t):
                steps = self._split_plan(raw)
                if len(steps) > 1:
                    return self._run_plan(steps)

        if re.fullmatch(r"(?:close|close helpie|helpie close|kapat|helpie(?:'yi|yi)? kapat)[!.? ]*", t):
            audit.log("Closed Helpie")
            self.on_quit()
            return "Closing Helpie."

        if re.search(r"\b(quit|exit|goodbye|good bye|see you|shut yourself down|"
                     r"kendini kapat|görüşürüz|helpie kapan)\b", t):
            self.on_quit()
            return "See you! Open Helpie again whenever you need me."

        if re.fullmatch(r"(good morning|morning|günaydın)[!. ]*", t) or \
                re.search(r"\b(morning briefing|daily briefing|brief me|briefing|"
                          r"günlük brifing|güne başla)\b", t):
            return actions.briefing(self.cfg.get("city", ""))

        if re.fullmatch(r"(hi|hello|hey|yo|good morning|good afternoon|good evening|"
                        r"merhaba|selam|selamlar|günaydın)[!. ]*", t):
            return random.choice(GREETINGS)
        if re.search(r"\b(who are you|your name|what are you|introduce yourself|"
                     r"sen kimsin|adın ne|kimsin)\b", t):
            return INTRO
        if re.search(r"\b(what can you do|help me|show commands|commands|abilities|"
                     r"ne yapabilirsin|yardım)\b", t):
            return HELP_TEXT

        # memory
        if re.search(r"\b(what do you (remember|know) about me|what do you remember|"
                     r"benim hakkımda ne (hatırlıyorsun|biliyorsun)|hafızanda ne var|"
                     r"ne hatırlıyorsun)\b", t):
            return memory.memory_summary()
        if re.search(r"\b(forget (everything|all|it all|me)|clear (your )?memory|"
                     r"wipe (your )?memory|hafızayı (temizle|sil)|her şeyi unut|unut beni)\b", t):
            return self._request_sensitive_action("clear_memory", {}, proposal_generation)
        match = re.search(r"^(?:please\s+)?(?:forget(?: that)?|unut)\s+(.+)$", raw, re.I)
        if match:
            return self._request_sensitive_action("forget_memory", {"text": match.group(1).strip()}, proposal_generation)
        match = re.search(r"^(?:please\s+)?(?:remember(?: that)?|keep in mind that|"
                          r"don'?t forget that)\s+(.+)$", raw, re.I)
        if not match:
            match = re.search(r"^(?:hatırla|unutma|aklında tut)[:\s]+(.+)$", raw, re.I)
        if not match:
            match = re.search(r"^(.+?)\s+(?:unutma|aklında tut|hatırla)$", raw, re.I)
        if match:
            item = memory.add(match.group(1))
            self._refresh_memory()
            return memory.remember_reply(item)

        # what is on the screen
        if (self._screen_capture_source.get() == "companion"
                and re.search(
                    r"\b(?:clear|remove|hide) (?:all )?(?:the )?(?:highlights?|annotations?|markers?)\b|"
                    r"\b(?:vurguları|işaretleri|işaretlemeleri) temizle\b", t)):
            self.on_event({"type": "visual_annotations", "items": [], "duration_ms": 0})
            return "I cleared the screen highlights."
        if (self._explicit_screen_request.get() or current_screen_request(t)
                or (not _NONCURRENT_SCREEN_RE.search(t) and CONTEXTUAL_VISUAL_RE.search(t))):
            return self._describe_screen(raw)

        # document summaries
        match = re.search(r"^(?:please\s+)?(?:summari[sz]e|sum up|give me a summary of)\s+"
                          r"(?:the\s+)?(?:document\s+|file\s+|pdf\s+|word\s+)?(.+)$", t)
        if not match:
            match = re.search(r"^(.+?)\s+(?:dosyasını|dosyayı|belgeyi)?\s*özetle$", t)
        if match:
            return documents.summarize(match.group(1).strip(), self.llm)

        # --- Routines (must be before time/weather to catch "save routine ... what time is it") ---
        if re.search(r"\b(save routine|create routine|new routine)\b", t):
            match = re.search(r"(?:save|create|new)\s+routine\s+(\w+)\s+(?:with\s+steps?\s+)?(.+)", t, re.I)
            if match:
                name = match.group(1)
                steps_text = match.group(2).strip()
                step_parts = re.split(r"\s+(?:and\s+then|then|after\s+that|sonra)\s+", steps_text, flags=re.I)
                steps = []
                for part in step_parts:
                    part = part.strip()
                    if not part:
                        continue
                    # Map natural language to handler names
                    action_map = {
                        "open": "open_app",
                        "close": "close_app",
                        "launch": "open_app",
                        "what": "what_time",  # custom handler for time
                        "time": "what_time",
                        "search": "web_search",
                        "google": "web_search",
                        "youtube": "web_search",
                        "volume": "volume",
                        "brightness": "brightness",
                        "screenshot": "screenshot",
                        "lock": "lock_screen",
                        "sleep": "sleep",
                        "shutdown": "power",
                        "restart": "power",
                        "note": "add_note",
                        "remind": "set_timer",
                        "calculate": "calculate",
                    }
                    action_match = re.match(r"(\w+)\s+(.+)", part)
                    if action_match:
                        action, args_str = action_match.groups()
                        handler_name = action_map.get(action.lower(), action.lower())
                        if handler_name == "what_time":
                            steps.append({"action": "what_time", "args": {"text": args_str}})
                        elif handler_name in ("open_app", "close_app", "launch"):
                            steps.append({"action": "open_app" if handler_name in ("open_app", "launch") else "close_app", "args": {"app": args_str}})
                        elif handler_name == "volume":
                            steps.append({"action": "volume", "args": {"direction": args_str}})
                        elif handler_name == "brightness":
                            steps.append({"action": "brightness", "args": {"direction": args_str}})
                        elif handler_name == "web_search":
                            steps.append({"action": "web_search", "args": {"query": args_str}})
                        else:
                            steps.append({"action": handler_name, "args": {"text": args_str}})
                    else:
                        steps.append({"action": part, "args": {}})
                if steps:
                    routines.save_routine(match.group(1), steps, f"Created from voice: {steps_text}")
                    return f"Routine '{match.group(1)}' saved with {len(steps)} step(s)."

        # Parse params from "with params key=value, key=value"
        def _extract_params(text):
            params = {}
            # Match "with params key=value, key=value" or "params key=value"
            param_match = re.search(r"\b(?:with\s+)?params?\s+(.+)$", text, re.I)
            if param_match:
                param_str = param_match.group(1)
                # Split by comma or "and"
                for pair in re.split(r"\s*,\s*|\s+and\s+", param_str):
                    pair = pair.strip()
                    if "=" in pair:
                        key, value = pair.split("=", 1)
                        params[key.strip()] = value.strip()
            return params

        if re.search(r"\b(run routine|execute routine)\b", t):
            match = re.search(r"(?:run|execute)\s+routine\s+(\w+)", t)
            if match:
                params = _extract_params(t)
                return self._run_routine(match.group(1), params)
        # Also support "run <routine_name>" as shorthand
        if re.search(r"^run\s+\w+", t):
            match = re.search(r"^run\s+(\w+)", t)
            if match:
                params = _extract_params(t)
                return self._run_routine(match.group(1), params)

        if re.search(r"\b(delete routine|remove routine)\b", t):
            match = re.search(r"(?:delete|remove)\s+routine\s+(\w+)", t)
            if match:
                return self._request_sensitive_action("delete_routine", {"name": match.group(1)}, proposal_generation)

        if re.search(r"\b(list routines?|show routines?|my routines?)\b", t):
            return self._list_routines()

        if re.search(r"\b(what time|the time|time is it|saat kaç)\b", t):
            return actions.now_time()
        if re.search(r"\b(what day|the date|today's date|which day|tarih|hangi gün)\b", t):
            return actions.now_date()

        if re.search(r"\b(weather|temperature|forecast|hava durumu|hava nasıl)\b", t):
            return actions.weather(self.cfg.get("city", ""))

        if re.search(r"\bbattery\b|\bcharge level\b|\bpil\b", t) and \
                re.search(r"(status|level|percent|how much|durum|kaç)", t):
            return actions.battery()
        if re.search(r"\b(cpu|ram|memory|system)\b", t) and \
                re.search(r"(usage|load|status|how much|kullanım|durum)", t):
            return actions.system_info()

        # volume
        match = re.search(r"(?:volume|ses)\s*(?:to|at|seviyesini|seviyesi)?\s*(?:%|yüzde)?\s*(\d{1,3})", t)
        if match:
            return actions.set_volume(int(match.group(1)))
        if re.search(r"\b(mute|sessize al|sustur|sessiz)\b", t):
            return actions.volume("mute")
        if re.search(r"\b(unmute|turn (the )?volume up|volume up|louder|sesi aç|sesi artır)\b", t):
            return actions.volume("up")
        if re.search(r"\b(turn (the )?volume down|volume down|quieter|lower the volume|sesi kıs|sesi azalt)\b", t):
            return actions.volume("down")

        # brightness
        match = re.search(r"brightness\s*(?:to|at)?\s*(\d{1,3})", t)
        if match:
            return actions.set_brightness(int(match.group(1)))
        if re.search(r"(increase|raise|up)\s+(the\s+)?brightness|parlakl[ıi][ğg][ıi]\s*(artır|yükselt)", t):
            return actions.brightness("up")
        if re.search(r"(decrease|lower|reduce|dim)\s+(the\s+)?(brightness|screen)|parlakl[ıi][ğg][ıi]\s*(kıs|azalt)", t):
            return actions.brightness("down")

        # media
        if re.search(r"\b(pause|stop) (the )?(music|video|playback)\b|\bmüziği durdur\b", t):
            return actions.media("pause")
        if re.search(r"\b(play|resume) (the )?(music|video)\b|\bmüziği (çal|oynat)\b", t):
            return actions.media("play")
        if re.search(r"\b(next (track|song))|sonraki (şarkı|parça)\b", t):
            return actions.media("next")
        if re.search(r"\b(previous|last) (track|song)|önceki (şarkı|parça)\b", t):
            return actions.media("prev")

        if re.search(r"\b(screenshot|screen shot|screen capture|capture the screen|ekran görüntüsü)\b", t):
            return self._request_sensitive_action("screenshot", {}, proposal_generation)

        if re.search(r"\b(lock (the )?(screen|pc|computer)|kilitle)\b", t) and "shut" not in t:
            return actions.lock_screen()

        if re.search(r"\b(shut ?down|turn off (the )?(pc|computer)|power off|bilgisayarı kapat)\b", t):
            return self._request_sensitive_action("power", {"mode": "shutdown"}, proposal_generation)
        if re.search(r"\b(restart|reboot|yeniden başlat)\b", t):
            return self._request_sensitive_action("power", {"mode": "restart"}, proposal_generation)
        if re.search(r"\b(sleep|suspend)\b", t) and re.search(r"(pc|computer|bilgisayar)", t):
            return self._request_sensitive_action("power", {"mode": "sleep"}, proposal_generation)
        if re.search(r"\b(cancel (the )?(shutdown|restart)|kapanmayı iptal)\b", t):
            return actions.cancel_shutdown()

        if re.search(r"recycle bin|geri dönüşüm", t) and re.search(r"(empty|clear|boşalt|temizle)", t):
            if self._in_plan:
                audit.log("Blocked destructive action in a plan", ok=False, source="action")
                return "Please request emptying the Recycle Bin separately so I can ask for confirmation."
            proposal = action_policy.review_direct_action("empty_recycle_bin", {})
            with self._model_proposal_lock:
                if proposal_generation != self._model_proposal_generation:
                    return "The action request was cancelled."
                if self._model_proposal is not None:
                    return "Another action is awaiting confirmation. Please answer yes or no."
                self._model_proposal = (proposal, time.monotonic() + 60.0)
            audit.log("Requested destructive action approval", source="action")
            return f"Proposed action: {proposal.preview}. Say yes to confirm or no to cancel."

        # notes
        match = re.search(r"(?:take a note|make a note|note that|add a note|not al)[:\s]+(.+)$", raw, re.I)
        if match:
            return actions.add_note(match.group(1).strip())
        if re.search(r"\b(read|show|list)\b.*\bnotes\b|\bnotlarımı (oku|göster)\b", t):
            return actions.read_notes()
        if re.search(r"\b(clear|delete|erase)\b.*\bnotes\b|\bnotlarımı sil\b", t):
            return self._request_sensitive_action("clear_notes", {}, proposal_generation)

        # clipboard
        if re.search(r"\bclipboard\b|\bpanoda\b|\bpanoyu\b|\bpanoya\b", t):
            reading = re.search(r"(read|show|what'?s? (?:on|in)|what is (?:on|in)|oku|göster|ne var)", t)
            writing = re.search(r"(copy|write|put|add|kopyala|yaz)", t)
            if reading and not writing:
                return actions.read_clipboard()
            match = re.search(
                r"(?:copy|put|write|add)\s+(.+?)\s+(?:to|into|in|on)\s+(?:the\s+|my\s+)?clipboard", t)
            if not match:
                match = re.search(
                    r"(?:copy|write|add|put)\s+(?:this\s+)?(?:to\s+|into\s+)?(?:the\s+|my\s+)?clipboard[:\s]+(.+)$", t)
            if not match:
                match = re.search(r"(.+?)\s+(?:panoya|panoyu)\s*(?:kopyala|yaz)", t)
            if match:
                return actions.write_clipboard(match.group(1).strip())
            return actions.read_clipboard()

        # windows
        if re.search(r"\b(show (?:the )?desktop|minimize everything|minimize all|masaüstünü göster)\b", t):
            return actions.show_desktop()
        if re.search(r"\b(list|show|what)\b.*\bwindows\b|\bopen windows\b|\baçık pencereler\b", t):
            return actions.window_titles()
        match = re.search(r"^(?:switch to|focus|activate|bring up|go to the)\s+(?:the\s+)?(.+?)(?:\s+window)?$", t)
        if match:
            return self._dispatch_direct_desktop("switch_window", {"name": match.group(1)})
        match = re.search(r"^(.+?)(?:'?[ae])?\s+(?:penceresine|penceresini)?\s*(?:geç|getir)$", t)
        if match:
            return self._dispatch_direct_desktop("switch_window", {"name": match.group(1)})

        # reminders (repeating or absolute time)
        schedule_match = _parse_repeat(t)
        if schedule_match and re.search(r"(remind|reminder|timer|alarm|hatırlat|hatırlatıcı)", t):
            schedule, hour, minute, weekday, end = schedule_match
            due = _next_due(hour, minute, schedule, weekday)
            return actions.add_reminder(_reminder_label(t, end), due, schedule)
        if re.search(r"(remind|reminder|hatırlat)", t):
            clock = _parse_clock(t)
            if clock:
                due, end = clock
                return actions.add_reminder(_reminder_label(t, end), due, "none")
        if re.search(r"\b(show|list|read|what are)\b.*\breminders?\b"
                     r"|\bhatırlatıcılar[ıi]m[ıi]?\b|\bhatırlatıcıları (göster|oku)\b", t):
            return actions.read_reminders()
        if re.search(r"\b(clear|delete|cancel|remove)\b.*\breminders?\b"
                     r"|\bhatırlatıcıları (sil|temizle)\b", t):
            return self._request_sensitive_action("clear_reminders", {}, proposal_generation)

        # timers
        match = re.search(
            r"(\d+(?:\.\d+)?)\s*(seconds?|secs?|minutes?|mins?|hours?|saniye|dakika|saat)\b(.*)", t)
        if match and re.search(r"(remind|reminder|timer|alarm|hatırlat|kur)", t):
            amount = float(match.group(1))
            unit = match.group(2)
            factor = 1 if unit.startswith(("sec", "saniye")) else 60 if unit.startswith(("min", "dakika")) else 3600
            label = match.group(3)
            label = re.sub(r"^(to|için|sonra)\s+", "", label.strip())
            label = re.sub(r"\b(remind|reminder|timer|alarm|hatırlat|kur|set|me)\b", " ", label)
            return actions.set_timer(amount * factor, re.sub(r"\s+", " ", label).strip(), self.on_speak)

        if re.search(r"\b(calculate|compute|how much is|what is|what's|hesapla|kaç eder)\b", t) and re.search(r"\d", t):
            return actions.calculate(t)
        if re.fullmatch(r"[\d\s+\-*/().,%]+", t):
            return actions.calculate(t)

        match = re.search(r"^(?:type|write|yaz)[:\s]+(.+)$", t)
        if match:
            return "Direct chat typing is unavailable. Use Commands → Review open windows to confirm an exact empty field."

        # files
        match = re.search(r"(?:open|find|aç)\s+(?:the\s+)?(?:file\s+)?(.+?)\s*(?:file|dosyasını|dosyayı)?$", t)
        if match and re.search(r"(file|dosya)", t):
            return "Opening a file by a partial name is unavailable until the exact target can be reviewed. Use Commands → Review files."
        match = re.search(r"open\s+(?:the\s+)?(desktop|downloads|documents|pictures|music|videos)"
                          r"|(masaüstü|indirilenler|belgeler|resimler|müzik|videolar)\s*(?:klasörünü|klasörü)?\s*aç", t)
        if match:
            return actions.open_folder(match.group(1) or match.group(2))

        # file organizer
        if re.search(r"\b(organize|sort|arrange|clean up|tidy|düzenle|sırala|temizle)\b", t) and \
           re.search(r"\b(desktop|downloads|documents|folder|klasör|masaüstü|indirilenler|belgeler)\b", t):
            folder = self._resolve_folder(t)
            if folder:
                by = "date" if re.search(r"\b(date|tarih|time)\b", t) else "type"
                dry = True
                result = actions.organize_folder(folder, by, dry)
                return self._format_organize_result(result, dry)
            return "Which folder should I organize? Try 'organize downloads by type'."

        if re.search(r"\b(organize|sort|arrange|clean up|tidy|düzenle|sırala|temizle)\b", t) and \
           re.search(r"\b(all|everything|hepsi|her yer)\b", t):
            by = "date" if re.search(r"\b(date|tarih|time)\b", t) else "type"
            dry = True
            results = actions.organize_all(by, dry)
            return self._format_organize_all_result(results, dry)

        if re.search(r"\b(duplicate|duplicates|copy|copies|kopyalar|tekrar)\b", t) and \
           re.search(r"\b(find|remove|delete|clean|bul|sil|temizle)\b", t):
            folder = self._resolve_folder(t) or Path.home() / "Downloads"
            dry = bool(re.search(r"\b(dry|preview|test|simulate|önizleme|find|bul)\b", t))
            result = actions.remove_duplicates(folder, dry)
            return self._format_duplicate_result(result, dry)

        if re.search(r"\b(empty folder|empty folders|boş klasör|boş klasörler)\b", t) and \
           re.search(r"\b(remove|delete|clean|sil|temizle)\b", t):
            folder = self._resolve_folder(t) or Path.home() / "Downloads"
            dry = bool(re.search(r"\b(dry|preview|test|simulate|önizleme)\b", t))
            result = actions.clean_empty_folders(folder, dry)
            return self._format_empty_folder_result(result, dry)

        # --- Email & Calendar ---
        if re.search(r"\b(read emails?|check emails?|show emails?|what emails?)\b", t):
            return self._dispatch_plugin_command("read email")
        if re.search(r"\b(send emails?|send mail|email to)\b", t):
            return self._dispatch_plugin_command("send email")
        if re.search(r"\b(calendar|upcoming events|my schedule|what meetings|ajanda|toplantılarım)\b", t):
            return self._dispatch_plugin_command("calendar")
        if re.search(r"\b(create event|schedule meeting|add to calendar)\b", t):
            return self._dispatch_plugin_command("create event")

        match = re.search(r"(https?://\S+|www\.\S+)", raw, re.I)
        if match and re.search(r"\b(?:open|visit|go to|aç|git)\b", t):
            return self._request_sensitive_action("open_url", {"url": match.group(1)}, proposal_generation)

        site_key = next((s for s in actions.SITES if s in t), None)
        if site_key and re.search(r"\b(open|go to|launch|aç|git|gir)\b", t):
            return self._request_sensitive_action("open_url", {"url": actions.SITES[site_key]}, proposal_generation)

        app_key = actions.resolve_app(alt)
        if app_key and any(verb in t for verb in CLOSE_VERBS):
            return self._request_sensitive_action("close_app", {"app": app_key}, proposal_generation)
        if app_key and any(verb in t for verb in OPEN_VERBS):
            return self._dispatch_direct_desktop("open_app", {"app": app_key})
        match = re.search(r"^(?:open|launch|start|run|aç|başlat|çalıştır)\s+(.+)$", alt)
        if match and not re.search(r"(file|dosya|folder|klasör|volume|ses|brightness|parlaklık)", match.group(1)):
            return self._dispatch_direct_desktop("open_app", {"app": match.group(1)})

        # search
        match = re.search(r"^(?:youtube|yt)\s+(.{2,})$", t)
        if match:
            return self._request_sensitive_action("web_search", {"query": match.group(1), "engine": "youtube"}, proposal_generation)
        if re.search(r"\b(search|look up|google|ara|araştır)\b", t):
            engine = "youtube" if "youtube" in t else "google"
            query = _clean_query(t)
            if len(query) > 1:
                return self._request_sensitive_action("web_search", {"query": query, "engine": engine}, proposal_generation)

        # --- Plugin commands (before LLM fallback) ---
        plugin_result = self._dispatch_plugin_command(t)
        if plugin_result:
            return plugin_result

        if self.llm.available:
            callback = _chat_stream.get()
            cancel = self._turn_cancel.get()
            plain_stream = False
            if callback and cancel is not None and not self._in_plan:
                try:
                    pieces = []
                    pending = ""
                    action = False
                    plain_stream = is_plain_information_request(raw)
                    stream = (self.llm.stream_text(raw, cancel, text_only=True) if plain_stream
                              else self.llm.stream_text(raw, cancel))
                    for piece in stream:
                        if cancel.is_set():
                            return ""
                        pieces.append(piece)
                        if action:
                            continue
                        pending += piece
                        marker = pending.find("[[")
                        if marker >= 0:
                            visible, pending, action = pending[:marker], "", True
                        elif pending.endswith("["):
                            visible, pending = pending[:-1], "["
                        else:
                            visible, pending = pending, ""
                        if visible:
                            callback(visible)
                    if cancel.is_set():
                        return ""
                    if pending and not action:
                        callback(pending)
                    reply = "".join(pieces).strip()
                except StreamUnavailable:
                    plain_stream = False
                    reply = self.llm.chat(raw)
                except StreamInterrupted:
                    return "The model connection ended before the answer was complete. Please try again."
            else:
                reply = self.llm.chat(raw)
            if reply:
                if plain_stream:
                    # This route cannot propose actions. Keep any already
                    # published plain prefix as the answer and discard markers.
                    return (reply.partition("[[")[0].strip() or
                            "I could not provide a plain-text explanation. Please rephrase your question.")
                cleaned, action = self._extract_action(reply)
                if action:
                    if self._in_plan:
                        audit.log("Blocked model action in a plan", ok=False, source="action")
                        return "I cannot run a model-proposed action inside a plan. Please ask for one action."
                    proposal = action_policy.review_model_action(*action)
                    if proposal is None:
                        audit.log("Blocked unsupported model action", ok=False, source="action")
                        return "I cannot perform that proposed action. Please request a supported action directly."
                    with self._model_proposal_lock:
                        if proposal_generation != self._model_proposal_generation:
                            return "The action request was cancelled."
                        if self._model_proposal and time.monotonic() >= self._model_proposal[1]:
                            self._model_proposal = None
                        if self._model_proposal is not None:
                            return "Another action is awaiting confirmation. Please answer yes or no."
                        self._model_proposal = (proposal, time.monotonic() + 60.0)
                    audit.log("Requested model action approval", source="action")
                    return f"Proposed action: {proposal.preview}. Say yes to confirm or no to cancel."
                return cleaned or reply
            if getattr(self.llm, "last_error", ""):
                return self.llm.last_error

        if re.search(r"\b(open|close|set|start|stop|turn|delete|show)\b", t):
            return "Sorry, I did not understand that. Could you rephrase it?"
        if not self.llm.available:
            return ("Local features (time, weather, open apps, notes, reminders, "
                    "calculations) work without a model. To chat and ask questions, "
                    "add a provider in Settings (Ctrl+H -> Settings -> AI Providers).")
        return "Sorry, something went wrong while answering."

    # ------------------------------------------------------------------ #
    def _describe_screen(self, prompt: str, guide_turn=None) -> str:
        cancel_event = self._turn_cancel.get()
        if cancel_event and cancel_event.is_set():
            return "Screen request cancelled."
        source = self._screen_capture_source.get()
        selection = self._screen_selection.get()
        if source != "companion" and (VISUAL_REQUEST_RE.search(prompt or "") or GENERATED_VISUAL_RE.search(prompt or "")):
            return "To write or mark something on your screen, open the companion with Ctrl+H and ask there."
        if not self._screen_capture_allowed.get():
            return "Screen reading is unavailable for this request. Open Helpie chat to choose a screen capture."
        if not self.cfg.get("screen_context_consent", False):
            if self._screen_capture_source.get() == "companion":
                return ("Screen access is off. In Settings → Voice, enable both full-chat screen access "
                        "and local live view for the Ctrl+H companion.")
            return ("Screen reading is off. Turn it on in Settings "
                    "(Settings → Voice → Allow full chat to read your screen).")
        if (self._screen_capture_source.get() == "companion"
                and not self.cfg.get("companion_live_view_consent", False)):
            return ("Local live screen view is off. Enable it in Settings before asking the "
                    "Ctrl+H companion to read your screen.")
        # A model or plugin action cannot grant screen access by supplying its own prompt.
        scope = scribble.capture_scope(
            self._explicit_screen_request.get(),
            selection.get("region") if selection and source == "companion" else None,
            self.cfg.get("screen_context_consent", False),
        )
        if scope == "none" or (selection and scope != "region"):
            return 'Ask directly, for example: “What is on my screen?”'
        if not self.llm.available:
            return ("Screen reading needs a configured AI provider in Settings "
                    "(Ctrl+H -> Settings -> AI Providers).")
        self.on_event({"type": "state", "value": "capturing"})
        annotate = source == "companion" and bool(
            guide_turn is not None or selection or VISUAL_REQUEST_RE.search(prompt or "")
            or GENERATED_VISUAL_RE.search(prompt or "")
            or SCREEN_SOLUTION_RE.search(prompt or "")
        )
        def target_window():
            if selection:
                window = tuple(selection.get("window") or ())
                return window if actions.selected_region_is_owned(window, selection.get("region")) else None
            return actions.foreground_window_identity()

        def target_display():
            if selection:
                return actions.selected_window_primary_display(tuple(selection.get("window") or ()))
            return actions.foreground_primary_display()

        if source == "companion":
            annotation_window = target_window() if annotate or selection else None
            annotation_display = target_display() if annotate or selection else None
            viewport = (selection.get("frame_info", {}).get("viewport") if selection else
                        viewport_guard.stamp(
                            annotation_window, begin=True,
                            authorized=lambda: (self.cfg.get("screen_context_consent")
                                                and self.cfg.get("companion_live_view_consent")
                                                and not (cancel_event and cancel_event.is_set())))
                        if annotate else None)
            if annotate and not viewport:
                return "I could not verify the viewport. Please select the area again."
            if selection and (not annotation_window or tuple(selection.get("window") or ()) != annotation_window):
                return "The selected window changed. Please select the area again."
            if not self._explicit_screen_request.get():
                return 'Ask directly, for example: “What is on my screen?” I only send a frame after that request.'
            try:
                import shell
                session = shell.live_capture_status(timeout=1.0)
                capture = None
                if session and session.get("companion_active") and not (cancel_event and cancel_event.is_set()):
                    if selection:
                        if selection.get("valid", lambda: False)():
                            capture = selection["crop"], selection["frame_info"]
                    else:
                        capture = shell.capture_primary_once(timeout=5.0)
            except Exception:
                capture = None
            if capture:
                image, metadata = capture
                try:
                    captured_ms = int(metadata.get("captured_at_ms", ""))
                    captured_at = dt.datetime.fromtimestamp(
                        captured_ms / 1000, tz=dt.timezone.utc,
                    ).astimezone().isoformat(timespec="seconds")
                    if (not annotate and not selection and not 0 <= int(time.time() * 1000) - captured_ms
                            <= screen_grounding.MAX_FRAME_AGE_MS):
                        capture = None
                except (TypeError, ValueError, OSError, OverflowError):
                    captured_at = "unknown"
                    if not annotate and not selection:
                        capture = None
                metadata = {
                    **metadata,
                    "captured_at": captured_at,
                    "target": metadata.get("target") or "Primary display",
                    "active_window": "not available",
                }
                if capture:
                    capture = image, metadata
        else:
            capture = actions.capture_screen_context()
        if (cancel_event and cancel_event.is_set()) or not self.cfg.get("screen_context_consent", False):
            return "Screen request cancelled."
        if source == "companion" and not self.cfg.get("companion_live_view_consent", False):
            return "Screen request cancelled."
        if not capture:
            self.on_event({"type": "state", "value": "thinking"})
            if source == "companion":
                return ("I could not get a fresh desktop frame. Check that screen reading is enabled, "
                        "the companion is open, and Windows allows screen capture, then try again.")
            return "I could not capture the screen."
        image, metadata = capture
        selected_image = None
        if selection:
            selected_image = image
            if (not selected_image or not selection.get("valid", lambda: False)()
                    or not annotation_window
                    or target_window() != annotation_window
                    or target_display() != annotation_display):
                return "I could not verify the selected area on the active primary display. Please select it again."
        frame_info = None
        if selection:
            frame_info = selection["frame_info"]
        elif annotate:
            frame_info = screen_grounding.frame_info(
                image, metadata, annotation_window, annotation_display)
            if (not frame_info or target_window() != annotation_window
                    or target_display() != annotation_display
                    or (guide_turn is not None and annotation_window != guide_turn[3])):
                return "I could not verify the target window and fresh screen frame. Please ask again."
        if selection and (target_window() != annotation_window or target_display() != annotation_display):
            return "The selected window changed. Please select the area again."
        if annotate and not viewport_guard.matches(annotation_window, viewport):
            return "The screen or target changed while I was answering. Please ask again."
        self.on_event({"type": "state", "value": "thinking"})
        capture_context = (
            f"Capture time: {metadata['captured_at']}. Target: {metadata['target']}. "
            f"Window context: {metadata['active_window'] or 'not available'}.\n\n"
        )
        remote = True
        if self.llm.provider == "ollama":
            endpoint = str(self.cfg.get("ollama_url", "http://localhost:11434"))
            remote = urlparse(endpoint).hostname not in {"localhost", "127.0.0.1", "::1"}
        elif self.llm.provider == "openai":
            endpoint = str(self.cfg.get("openai_url", ""))
            remote = urlparse(endpoint).hostname not in {"localhost", "127.0.0.1", "::1"}
        if guide_turn and actions.foreground_window_identity() != guide_turn[3]:
            return "Return to the walkthrough window and ask for the next step."
        if ((cancel_event and cancel_event.is_set()) or not self.cfg.get("screen_context_consent")
                or (source == "companion" and not self.cfg.get("companion_live_view_consent"))):
            return "Screen request cancelled."
        if source == "companion":
            try:
                session = shell.live_capture_status(timeout=1.0)
            except Exception:
                session = None
            if not session or not session.get("companion_active"):
                return "Screen request cancelled."
            if (annotate or selection) and (target_window() != annotation_window
                                            or target_display() != annotation_display):
                return "The screen or target changed while I was answering. Please ask again."
        if ((cancel_event and cancel_event.is_set()) or not self.cfg.get("screen_context_consent")
                or (source == "companion" and not self.cfg.get("companion_live_view_consent"))):
            return "Screen request cancelled."
        if selection and not selection.get("valid", lambda: False)():
            return "The selected area expired or changed. Please select it again."
        self.on_event({"type": "screen_frame_transfer", "active": True, "remote": remote})
        answer = None
        focused_math = bool(selection and (SCREEN_SOLUTION_RE.search(prompt or "")
                            or re.search(r"\b(?:equation|expression|denklem\w*)\b", prompt or "", re.I)))
        try:
            if ((cancel_event and cancel_event.is_set()) or not self.cfg.get("screen_context_consent")
                    or (source == "companion" and not self.cfg.get("companion_live_view_consent"))):
                return "Screen request cancelled."
            if selection and (not selection.get("valid", lambda: False)()
                              or target_window() != annotation_window or target_display() != annotation_display):
                return "The selected area changed. Please select it again."
            if focused_math and self._focus_turn.get() != self._focus_generation:
                return "Screen request cancelled."
            if annotate and viewport_guard.stamp(annotation_window) != viewport:
                return "The screen or target changed while I was answering. Please ask again."
            math_request = bool(SCREEN_SOLUTION_RE.search(prompt or ""))
            transcription_instruction = (
                "\nIf exactly one requested mathematical expression or equation is clearly legible, "
                "include its complete original transcription on a separate line as "
                "[[HELPIE_MATH]] followed immediately by the expression. "
                "Omit this line for ambiguity, non-math problems, or incomplete expressions."
                if math_request else "")
            answer = self.llm.vision(
                capture_context + ("The image contains only the user's selected area. "
                                   "If it contains multiple plausible targets, ask which one the user means. "
                                   if selection and not focused_math else "")
                + (focus_question.INSTRUCTION if focused_math else
                   (prompt or "What is on my screen right now?") + transcription_instruction),
                selected_image or image, annotate=annotate and not focused_math,
            )
        except VisionRequestError as exc:
            return str(exc)
        finally:
            if focused_math:
                capture = image = selected_image = None
            self.on_event({"type": "screen_frame_transfer", "active": False, "remote": False})
            if source == "companion":
                audit.log(
                    "Requested companion screen analysis from "
                    + ("a remote AI provider" if remote else "a local AI provider"),
                    metadata["target"], ok=bool(answer), source="screen",
                )
        if ((cancel_event and cancel_event.is_set()) or not self.cfg.get("screen_context_consent")
                or (source == "companion" and not self.cfg.get("companion_live_view_consent"))):
            return "Screen request cancelled."
        if selection:
            if (target_window() != annotation_window
                    or target_display() != annotation_display):
                return "The selected area changed while I was answering. Please select it again."
        if not answer:
            return ("I could not read the screen with this model. Check that the selected model "
                    "supports images and that the provider is reachable.")
        geometry_lesson = None
        if focused_math:
            if (not selection.get("valid", lambda: False)()
                    or viewport_guard.stamp(annotation_window) != viewport
                    or self._focus_turn.get() != self._focus_generation):
                return "The selected area changed. Please select it again."
            candidates = focus_question.read_candidates(answer)
            if not candidates:
                return "I could not read one complete expression reliably. Please type it or select the area again."
            if len(candidates) > 1:
                with self._focus_lock:
                    if (self._focus_turn.get() != self._focus_generation
                            or (cancel_event and cancel_event.is_set())
                            or not self.cfg.get("screen_context_consent")
                            or not self.cfg.get("companion_live_view_consent")
                            or not selection.get("valid", lambda: False)()):
                        return "Screen request cancelled."
                    self._focus_pending = {
                        "candidates": candidates, "source": source, "expires": time.monotonic() + 30,
                        "window": annotation_window, "display": annotation_display, "viewport": viewport,
                        "frame_info": {k: v for k, v in frame_info.items() if k != "viewport"},
                        "selection": {k: selection[k] for k in ("window", "region", "bounds")},
                    }
                return focus_question.choices_text(candidates)
            expression = focus_question.choose([item["text"] for item in candidates], True)
            geometry = geometry_steps.solve_lesson(expression)
            geometry_lesson = geometry[0] if geometry else None
            if not geometry_lesson and not math_teaching.solve_focused([expression], True):
                return "I could not verify the complete expression. Please type it or select the area again."
            underline = self._focus_underline(candidates[0]["box"])
            answer = (("Verified triangle." if geometry_lesson else "[[HELPIE_MATH]]" + expression)
                      + "\n" + VISUAL_RESPONSE_MARKER
                      + json.dumps({"version": 1, "items": [underline]}))
            math_request = True
        had_transcription = math_request and "[[HELPIE_MATH]]" in answer
        answer, lesson = math_teaching.screen_transcription(answer) if math_request else (answer, None)
        if geometry_lesson:
            lesson = geometry_lesson
        unverified = had_transcription and not lesson
        missing_math = math_request and not had_transcription and not lesson
        if annotate:
            answer, items = _parse_visual_response(answer)
            if _visual_answer_ambiguous(answer):
                return answer
            if missing_math and (_numeric_screen_answer(answer) or any(
                    item.get("kind") == "equation" for item in items)):
                answer += " This answer could not be verified locally."
                items = [item for item in items if item.get("kind") in {"underline", "pin", "callout"}]
                for item in items:
                    item.pop("explanation", None)
            if unverified:
                answer = ("I could not verify the complete equation locally. "
                          "Please provide one legible arithmetic expression or linear or quadratic equation.")
                items = [item for item in items if item.get("kind") in {"underline", "pin", "callout"}]
                for item in items:
                    item.pop("explanation", None)
            if lesson:
                answer = math_teaching.lesson_text(lesson)
                for item in items:
                    if item.get("kind") == "equation":
                        item["text"] = lesson["answer"][:120]
                    if item.get("explanation") and item["explanation"] not in answer:
                        item.pop("explanation", None)
            # Refine in the same coordinate system the model saw, before mapping a crop.
            if not focused_math:
                _align_equation_underline(selected_image or image, items)
            if selection:
                stamps = (screen_grounding.projection_stamp(annotation_display, viewport),
                          screen_grounding.projection_stamp(target_display(), viewport_guard.stamp(annotation_window)))
                items = scribble.map_items(items, dict(selection, projection_stamps=stamps))
            # Explicit requests for a particular mark cannot be satisfied by
            # an unrelated model-proposed mark.
            requested_underline = bool(re.search(
                r"\b(?:underline|alt[ıi]n[ıi] çiz|alt[ıi]n[ıi] ciz)\b", prompt or "", re.I))
            if requested_underline:
                items = [item for item in items if item["kind"] == "underline"]
            elif GENERATED_VISUAL_RE.search(prompt or "") and re.search(
                    r"\b(?:graph|plot|grafik\w*|grafiğ\w*|grafig\w*)\b", prompt or "", re.I):
                items = [item for item in items if item["kind"] == "graph"]
            elif (GENERATED_VISUAL_RE.search(prompt or "") and re.search(
                    r"\b(?:geometry|geometric|geometri\w*)\b", prompt or "", re.I)):
                items = [item for item in items if item["kind"] == "geometry"]
            elif (re.search(r"^\s*(?:(?:please|hey)\s+|(?:can|could|would|will) you\s+"
                            r"(?:please\s+)?)*(?:write|put)\b", prompt or "", re.I)
                  or (GENERATED_VISUAL_RE.search(prompt or "") and re.search(
                      r"\b(?:equation|formula|denklem\w*|formül\w*)\b", prompt or "", re.I))
                  or re.search(r"\byaz(?:ar mısın|abilir misin)?(?:[.!?\s]*$)", prompt or "", re.I)):
                items = [item for item in items if item["kind"] == "equation"]
            if not items and (not lesson or requested_underline
                              or VISUAL_REQUEST_RE.search(prompt or "")
                              or GENERATED_VISUAL_RE.search(prompt or "")):
                return (answer + " I could not place a reliable mark. Please ask again with the target visible.").strip()
            visible_items = items[:1] if guide_turn else items
            if items or lesson:
                if cancel_event and cancel_event.is_set():
                    return "Screen request cancelled."
                # A request owns exactly one frame. The overlay checks target and
                # viewport evidence independently before displaying the marks.
                age = int(time.time() * 1000) - frame_info["captured_at_ms"]
                if not 0 <= age <= screen_grounding.MAX_TURN_AGE_MS:
                    return "The screen or target changed while I was answering. Please ask again."
                with self._guide_lock:
                    if (cancel_event and cancel_event.is_set()) or not (
                            self.cfg.get("screen_context_consent")
                            and self.cfg.get("companion_live_view_consent")):
                        return "Screen request cancelled."
                    if focused_math and (self._focus_turn.get() != self._focus_generation
                                         or not selection.get("valid", lambda: False)()):
                        return "Screen request cancelled."
                    if (target_window() != annotation_window
                            or target_display() != annotation_display
                            or viewport_guard.stamp(annotation_window) != viewport
                            or (guide_turn is not None and self._guide is not guide_turn)):
                        return "The screen or target changed while I was answering. Please ask again."
                    if visible_items:
                        self.on_event({"type": "visual_annotations", "_viewport": viewport,
                                       "_frame_info": {k: v for k, v in frame_info.items() if k != "viewport"},
                                       "_selection": ({k: selection[k] for k in ("window", "region", "bounds")}
                                                      if selection else None),
                                       "_cancel_event": cancel_event,
                                       "items": visible_items,
                                       "duration_ms": 12000})
                    if (guide_turn is None and SCREEN_SOLUTION_RE.search(prompt or "") and
                            annotation_window == actions.foreground_window_identity() and
                            not (cancel_event and cancel_event.is_set())):
                        self._guide = (prompt[:500], answer[:600], time.monotonic()+180, annotation_window)
        if ((cancel_event and cancel_event.is_set()) or not self.cfg.get("screen_context_consent")
                or (source == "companion" and not self.cfg.get("companion_live_view_consent"))):
            return "Screen request cancelled."
        if focused_math and self._focus_turn.get() != self._focus_generation:
            return "Screen request cancelled."
        if lesson and not _visual_answer_ambiguous(answer):
            lesson = teaching_profile.present(lesson, self.cfg.get("teaching_v1"))
            answer = math_teaching.lesson_text(lesson)
            self.on_event({"type": "math_lesson", "lesson": lesson})
        elif unverified and not annotate and not _visual_answer_ambiguous(answer):
            answer = ("I could not verify the complete equation locally. "
                      "Please provide one legible arithmetic expression or linear or quadratic equation.")
        elif missing_math and not annotate and _numeric_screen_answer(answer) and not _visual_answer_ambiguous(answer):
            answer += " This answer could not be verified locally."
        return answer

    @staticmethod
    def _extract_action(reply: str) -> tuple[str, Optional[tuple[str, dict]]]:
        match = re.search(r"\[\[ACTION\]\]\s*(\{.*?\})\s*$", reply, re.S)
        if not match:
            return reply.strip(), None
        try:
            payload = json.loads(match.group(1))
            name = str(payload.get("name", "")).strip()
            if name:
                return reply[: match.start()].strip(), (name, payload.get("args") or {})
        except (json.JSONDecodeError, AttributeError):
            pass
        return reply.strip(), None

    @staticmethod
    def _audit_entry(name: str, args: dict) -> tuple[str, str, str]:
        """Human readable (title, detail, source) for the audit log, or empty strings."""
        text = str(args.get("app") or args.get("text") or args.get("name")
                   or args.get("query") or args.get("url") or "").strip()
        mapping = {
            "remember": ("Remembered a fact", text, "action"),
            "read_screen": ("Looked at the screen", str(args.get("prompt", "")), "action"),
            "summarize_file": ("Summarised a document", text, "action"),
            "run_routine": ("Ran routine", text, "routine"),
            "save_routine": ("Saved routine", text, "routine"),
            "delete_routine": ("Deleted routine", text, "routine"),
        }
        entry = mapping.get(name)
        if not entry:
            return ("", "", "")
        return entry

    def _dispatch_direct_desktop(self, name: str, args: dict) -> str:
        proposal = action_policy.review_direct_action(name, args)
        if proposal is None:
            audit.log("Blocked invalid desktop action", ok=False, source="action")
            return "I could not use that application or window name."
        return self._dispatch(proposal.name, proposal.args)

    def _request_sensitive_action(self, name: str, args: dict, generation: int, *, chat=None,
                                  connection=None) -> str:
        proposal = action_policy.review_direct_action(name, args)
        if proposal is None:
            return "I could not validate that action."
        if self._in_plan:
            audit.log("Blocked sensitive action in a plan", ok=False, source="action")
            return "Please request that action separately so I can ask for confirmation."
        with self._model_proposal_lock:
            if generation != self._model_proposal_generation:
                return "The action request was cancelled."
            if self._model_proposal is not None:
                return "Another action is awaiting confirmation. Please answer yes or no."
            self._model_proposal = (proposal, time.monotonic() + 60.0)
            self._model_proposal_chat = chat
            self._model_proposal_connection = connection
        audit.log("Requested sensitive action approval", source="action")
        return f"Proposed action: {proposal.preview}. Say yes to confirm or no to cancel."

    def _dispatch(self, name: str, args: dict, confirmed: bool = False) -> str:
        if name == "close_app":
            proposal = action_policy.review_direct_action(name, args)
            if not confirmed or proposal is None:
                audit.log("Blocked unconfirmed app closure", ok=False, source="action")
                return "Please request app closure separately and confirm it."
            return actions.close_app(proposal.args["app"])
        if name == "screenshot":
            if not confirmed or action_policy.review_direct_action(name, args) is None:
                audit.log("Blocked unconfirmed screenshot", ok=False, source="action")
                return "Please request a screenshot separately and confirm it."
            try:
                return actions.screenshot()
            except Exception:
                audit.log("Screenshot failed", ok=False, source="action")
                return "I could not save the screenshot."
        if name in {"web_search", "open_url", "open_site"}:
            if name == "open_site":
                return "Please request the site directly and confirm its address."
            proposal = action_policy.review_direct_action(name, args)
            if not confirmed or proposal is None:
                audit.log("Blocked unconfirmed external action", ok=False, source="action")
                return "Please request that external action separately and confirm it."
            try:
                result = (actions.open_url(proposal.args["url"]) if name == "open_url" else
                          actions.web_search(proposal.args["query"], proposal.args["engine"]))
            except Exception:
                audit.log("External action failed", ok=False, source="action")
                return "I could not complete the external action."
            return result
        if name in {"power", "clear_notes", "clear_reminders", "clear_memory", "forget_memory", "delete_routine"}:
            proposal = action_policy.review_direct_action(name, args)
            if not confirmed or proposal is None:
                audit.log("Blocked unconfirmed sensitive action", ok=False, source="action")
                return "Please request that action separately and confirm it."
            if name == "power":
                return self._power(proposal.args["mode"])
            try:
                if name == "clear_memory":
                    count = memory.clear()
                    self._refresh_memory()
                    result = f"Memory cleared. I forgot {count} thing{'s' if count != 1 else ''}."
                elif name == "forget_memory":
                    removed = memory.remove(proposal.args["text"])
                    self._refresh_memory()
                    result = "Forgotten." if removed else "I could not find that exact memory."
                elif name == "delete_routine":
                    result = self._delete_routine(proposal.args["name"])
                else:
                    result = actions.clear_notes() if name == "clear_notes" else actions.clear_reminders()
            except Exception:
                audit.log("Sensitive action failed", ok=False, source="action")
                return "I could not complete that action."
            audit.log("Processed confirmed data action", source="action")
            return result
        if name == "type_text":
            return "To insert text into another app, use Commands → Review open windows and confirm the exact empty field."
        if name == "empty_recycle_bin":
            if not confirmed or args != {}:
                audit.log("Blocked unconfirmed destructive action", ok=False, source="action")
                return "Please request emptying the Recycle Bin directly and confirm it."
            return actions.empty_recycle_bin()
        try:
            minutes = float(args.get("minutes", 0) or 0)
        except (TypeError, ValueError):
            minutes = 0.0

        handlers: dict[str, Callable[[dict], str]] = {
            "open_app": lambda a: actions.open_app(str(a.get("app", ""))),
            "set_volume": lambda a: actions.set_volume(float(a.get("percent", 50))),
            "volume": lambda a: actions.volume(str(a.get("direction", "up"))),
            "set_brightness": lambda a: actions.set_brightness(int(a.get("percent", 50))),
            "add_note": lambda a: actions.add_note(str(a.get("text", ""))),
            "set_timer": lambda a: actions.set_timer(minutes * 60, str(a.get("label", "")), self.on_speak),
            "set_reminder": lambda a: actions.set_timer(minutes * 60, str(a.get("label", "")), self.on_speak),
            "read_clipboard": lambda a: actions.read_clipboard(),
            "write_clipboard": lambda a: actions.write_clipboard(str(a.get("text", ""))),
            "switch_window": lambda a: actions.switch_window(str(a.get("name", ""))),
            "show_desktop": lambda a: actions.show_desktop(),
            "read_reminders": lambda a: actions.read_reminders(),
            "lock_screen": lambda a: actions.lock_screen(),
            "calculate": lambda a: actions.calculate(str(a.get("expression", ""))),
            "weather": lambda a: actions.weather(self.cfg.get("city", "")),
            "battery": lambda a: actions.battery(),
            "system_info": lambda a: actions.system_info(),
            "remember": lambda a: self._remember(str(a.get("text", ""))),
            "read_screen": lambda a: self._describe_screen(str(a.get("prompt", ""))),
            "summarize_file": lambda a: documents.summarize(str(a.get("query", "")), self.llm),
            "briefing": lambda a: actions.briefing(self.cfg.get("city", "")),
            "plan": lambda a: self._run_plan(a.get("steps") or []),
            "what_time": lambda a: actions.now_time(),
            "plan": lambda a: self._run_plan(a.get("steps") or []),
            "run_routine": lambda a: self._run_routine(a.get("name", ""), a.get("params", {})),
            "save_routine": lambda a: self._save_routine(a.get("name", ""), a.get("steps", []), a.get("description", "")),
            "delete_routine": lambda a: self._delete_routine(a.get("name", "")),
            "list_routines": lambda a: self._list_routines(),
        }
        handler = handlers.get(name)
        if not handler:
            return ""
        title, detail, source = self._audit_entry(name, args)
        try:
            result = handler(args)
        except Exception:
            if title:
                audit.log(title, detail, ok=False, source=source)
            return "Something went wrong while doing that."
        if title:
            audit.log(title, detail, source=source)
        return result

    def _remember(self, text: str) -> str:
        item = memory.add(text)
        self._refresh_memory()
        return memory.remember_reply(item)

    @staticmethod
    def _connected_settings_digest(plugin) -> bytes:
        settings = getattr(plugin, "settings", {})
        settings = settings.copy() if isinstance(settings, dict) else {}
        encoded = json.dumps(settings, sort_keys=True, ensure_ascii=True, default=str).encode("utf-8")
        return hashlib.sha256(encoded).digest()

    def _connected_source_current(self, connection) -> bool:
        name, plugin, instance, revision, lifecycle, digest = connection
        with PLUGIN_STATE_LOCK:
            app = getattr(self, "_app", None)
            plugins = getattr(getattr(app, "plugins", None), "plugins", {})
            return (plugins.get(name) is plugin and plugin.enabled and plugin.reviewed
                    and plugin.instance is instance and getattr(plugin, "settings_revision", 0) == revision
                    and getattr(plugin, "lifecycle_revision", 0) == lifecycle
                    and self._connected_settings_digest(plugin) == digest)

    def _connected_browser_request(self, text: str, generation: int) -> Optional[str]:
        app = getattr(self, "_app", None)
        chat = getattr(getattr(app, "history", None), "current", None)
        opening = re.fullmatch(r"(?:open result (\d{1,4})(?: in (?:the )?browser)?|(\d{1,4})\.? sonucu (?:tarayıcıda |tarayicida )?(?:aç|ac))[.!?]?", text, re.I)
        if opening:
            index = int(opening.group(1) or opening.group(2)) - 1
            with self._model_proposal_lock:
                saved = self._browser_results
                if saved and time.monotonic() >= saved[2]:
                    self._browser_results = saved = None
                if (generation != self._model_proposal_generation or not saved
                        or saved[0] != chat or not 0 <= index < len(saved[1])):
                    return "Choose a number from the latest connected-app search in this chat."
                url = saved[1][index]
                connection = saved[3][index]
                self._browser_results = None
            if not self._connected_source_current(connection):
                return "That connection changed. Search again before opening a result."
            return self._request_sensitive_action("open_url", {"url": url}, generation, chat=chat,
                                                  connection=connection)

        match = re.fullmatch(r"(?:search (connected apps|github|notion) for (.+)|(bağlı uygulamalarda|bagli uygulamalarda|github|notion) (.+?) ara|(github|notion) (?:search|ara) (.+))", text, re.I)
        if not match:
            return None
        source, query = next((s.lower(), q.strip()) for s, q in zip(match.groups()[::2], match.groups()[1::2]) if s)
        if not action_policy.valid_desktop_text(query) or len(query) > 256:
            return "Enter a single search query of up to 256 characters."
        if not chat:
            return "Open a chat before searching connected apps."
        with self._model_proposal_lock:
            if generation != self._model_proposal_generation:
                return "Search cancelled."
            self._browser_results = None
            self._browser_search_id += 1
            search_id = self._browser_search_id
        plugins = getattr(getattr(app, "plugins", None), "plugins", {})
        urls, lines, sections, connections = [], [], [], []
        for name in ([source] if source in {"github", "notion"} else ["github", "notion"]):
            with self._model_proposal_lock:
                if (generation != self._model_proposal_generation or search_id != self._browser_search_id
                        or chat != getattr(getattr(app, "history", None), "current", None)
                        or (self._turn_cancel.get() and self._turn_cancel.get().is_set())):
                    return "Search cancelled."
            # Commit the search to this connection and immutable settings together.
            # Network I/O runs after releasing the state lock.
            with PLUGIN_STATE_LOCK, self._model_proposal_lock:
                if (generation != self._model_proposal_generation or search_id != self._browser_search_id
                        or chat != getattr(getattr(app, "history", None), "current", None)
                        or (self._turn_cancel.get() and self._turn_cancel.get().is_set())):
                    return "Search cancelled."
                plugin = plugins.get(name)
                if not plugin or not plugin.enabled or not plugin.reviewed or not plugin.instance:
                    continue
                instance = plugin.instance
                connection = (name, plugin, instance, getattr(plugin, "settings_revision", 0),
                              getattr(plugin, "lifecycle_revision", 0),
                              self._connected_settings_digest(plugin))
                settings = getattr(plugin, "settings", {})
                snapshot = MappingProxyType(settings.copy() if isinstance(settings, dict) else {})
            def authorize_search():
                # Linearize permission to start immediately before the HTTP request.
                with PLUGIN_STATE_LOCK, self._model_proposal_lock:
                    return (self._connected_source_current(connection)
                            and generation == self._model_proposal_generation
                            and search_id == self._browser_search_id
                            and chat == getattr(getattr(app, "history", None), "current", None)
                            and not (self._turn_cancel.get() and self._turn_cancel.get().is_set()))
            try:
                rows = instance.search_links(query, settings=snapshot, authorize=authorize_search)
            except Exception:
                if not self._connected_source_current(connection):
                    sections.append((name, None, "Connection changed during search."))
                    continue
                sections.append((name, None, "Search failed. Check the connection and plugin settings."))
                audit.log(f"{name} search failed", ok=False, source="plugin")
                continue
            if not self._connected_source_current(connection):
                sections.append((name, None, "Connection changed during search."))
                continue
            audit.log(f"Searched {name}", source="plugin")
            valid_rows = []
            for title, url, detail in rows[:5]:
                if not isinstance(url, str):
                    continue
                if name == "github":
                    valid = re.fullmatch(r"https://github\.com/[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", url)
                    valid = valid and all(part not in {".", ".."} for part in url.split("/")[-2:])
                else:
                    valid = re.fullmatch(r"https://www\.notion\.so/[0-9a-f]{32}", url)
                if valid:
                    valid_rows.append((title, url, detail))
            sections.append((name, connection, valid_rows))
        with PLUGIN_STATE_LOCK, self._model_proposal_lock:
            if (generation != self._model_proposal_generation or search_id != self._browser_search_id
                    or chat != getattr(getattr(app, "history", None), "current", None)
                    or (self._turn_cancel.get() and self._turn_cancel.get().is_set())):
                return "Search cancelled."
            for name, connection, rows in sections:
                if connection is None:
                    lines.append(f"{name}: {rows}")
                    continue
                if not self._connected_source_current(connection):
                    lines.append(f"{name}: Connection changed during search.")
                    continue
                if not rows:
                    lines.append(f"{name}: No matches.")
                for title, url, detail in rows:
                    urls.append(url)
                    connections.append(connection)
                    title = " ".join(str(title).split())[:160]
                    detail = " ".join(str(detail).split())[:160]
                    lines.append(f"{len(urls)}. [{name}] {title} — {detail}")
            self._browser_results = (chat, tuple(urls), time.monotonic() + 180.0, tuple(connections))
        if urls:
            lines.append("Say ‘open result 1’ to open a match in your browser.")
        return "\n".join(lines) or "Enable GitHub or Notion under Settings → Plugins to search connected apps."

    def _dispatch_plugin_command(self, text: str) -> str:
        """Check if any enabled plugin has a command matching the input."""
        try:
            # Get plugins from the app (if available)
            if not hasattr(self, '_app') or not self._app:
                return ""
            plugins = self._app.plugins
            if not plugins:
                return ""
            for plugin in plugins.plugins.values():
                if not plugin.enabled or not plugin.reviewed or not plugin.instance:
                    continue
                # Check if plugin has get_commands method
                if hasattr(plugin._api, 'get_commands'):
                    commands = plugin._api.get_commands()
                    for cmd_name, cmd_info in commands.items():
                        patterns = cmd_info.get("patterns", [])
                        for pattern in patterns:
                            if re.search(pattern, text, re.I):
                                if (plugin.manifest.name, cmd_name) not in action_policy.READ_ONLY_PLUGIN_COMMANDS:
                                    audit.log("Blocked plugin action without review", ok=False, source="plugin")
                                    return "This plugin action is unavailable until it can be reviewed and confirmed."
                                # Found matching pattern, call the handler
                                handler = cmd_info.get("handler")
                                if handler and callable(handler):
                                    # handler is a bound method, call with args keyword
                                    try:
                                        result = handler(args={})
                                    except TypeError:
                                        # Fallback for handlers that don't accept args
                                        result = handler()
                                    audit.log("Ran plugin command", cmd_name, source="plugin")
                                    return result
        except Exception:
            pass
        return ""

    @staticmethod
    def _power(mode: str) -> str:
        if mode == "restart":
            return actions.shutdown_pc(restart=True)
        if mode == "sleep":
            return actions.sleep_pc()
        return actions.shutdown_pc()

    def _run_routine(self, name: str, params: dict = None) -> str:
        if not hasattr(self, '_app') or not self._app:
            return "Routines not available."
        routine = routines.get_routine(name)
        if routine and any(not isinstance(step, dict) or step.get("action") not in action_policy.ROUTINE_ALLOWED_ACTIONS
                           for step in routine.get("steps", [])):
            return "This routine contains actions that must be requested separately and reviewed. No steps were run."
        return routines.run_routine(name, params, executor=self._execute_routine_step)

    def _execute_routine_step(self, step_name: str, step_args: dict) -> str:
        # Reuse the existing _dispatch for routine steps
        if step_name not in action_policy.ROUTINE_ALLOWED_ACTIONS:
            return "This action must be requested separately and confirmed."
        if step_name in {"open_app", "close_app", "switch_window"}:
            return self._dispatch_direct_desktop(step_name, step_args)
        return self._dispatch(step_name, step_args)

    def _save_routine(self, name: str, steps: list, description: str = "") -> str:
        if not name:
            return "Routine name required."
        if not steps:
            return "At least one step required."
        if routines.save_routine(name, steps, description):
            return f"Routine '{name}' saved."
        return "Failed to save routine."

    def _delete_routine(self, name: str) -> str:
        if not name:
            return "Routine name required."
        if routines.delete_routine(name):
            return f"Routine '{name}' deleted."
        return f"Routine '{name}' not found."

    def _list_routines(self) -> str:
        items = routines.list_routines()
        if not items:
            return "No routines saved. Say 'save routine ...' to create one."
        lines = ["📋 Saved routines:"]
        for r in items:
            lines.append(f"  • {r['name']}: {r['description']} ({len(r['steps'])} steps)")
        return "\n".join(lines)

    def summary(self) -> str:
        now = dt.datetime.now()
        who = self.cfg.get("user_name") or "there"
        return (f"Hi {who}. It is {now.hour:02d}:{now.minute:02d}. "
                "Press Control H any time you want to talk, or type below.")
