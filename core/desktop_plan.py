"""Immutable, reviewable desktop plans. Building a plan never performs actions."""
from __future__ import annotations

from dataclasses import dataclass
import json
import re

import action_policy

_MODEL_APPS = {name.casefold(): name for name in (
    "Notepad", "Calculator", "Chrome", "Edge", "Firefox", "Word", "Excel",
    "Paint", "Visual Studio Code", "Not Defteri", "Hesap Makinesi", "Boya")}


def model_request(text):
    """Extract only reviewed app names from an explicit, bounded plan request."""
    if not isinstance(text, str) or len(text) > 300:
        return None
    text = re.sub(r"^(?:please\s+)?(?:open|launch)\s+", "", text.strip(), flags=re.I)
    text = re.sub(r"\s+(?:aç|çalıştır)[.!]?$", "", text, flags=re.I)
    parts = re.split(r"\s+(?:then|and|sonra|ve)\s+|\s*,\s*", text, flags=re.I)
    if not 1 <= len(parts) <= 8:
        return None
    names = [_MODEL_APPS.get(re.sub(r"^(?:open|launch)\s+", "", p.strip(), flags=re.I).casefold())
             for p in parts]
    return names if all(names) else None


def model_steps(raw, requested):
    """Reject additions, substitutions, extra fields and unreviewed model actions."""
    if not isinstance(raw, str) or len(raw) > 6000 or not requested:
        return None

    def unique(pairs):
        result = {}
        for key, value in pairs:
            if key in result:
                raise ValueError("Duplicate field.")
            result[key] = value
        return result

    try:
        steps = json.loads(raw, object_pairs_hook=unique)
        plan = build_plan(steps, source="model")
        if ([s.name for s in plan.steps] != ["open_app"] * len(requested)
                or [s.argument("app") for s in plan.steps] != requested):
            return None
        return steps
    except (ValueError, TypeError, KeyError, RecursionError):
        return None


@dataclass(frozen=True)
class Step:
    name: str
    args: tuple[tuple[str, str], ...]
    target: str
    expected: str
    preview: str

    def argument(self, key: str) -> str:
        return dict(self.args)[key]


@dataclass(frozen=True)
class Plan:
    source: str
    steps: tuple[Step, ...]
    preview: str


def check_step(expected: tuple, actual: tuple, cancelled: bool) -> str:
    """Allow dispatch only for the same complete, freshly read identity."""
    if (cancelled or not isinstance(expected, tuple) or not expected
            or not isinstance(actual, tuple) or not actual or expected != actual):
        return "stop"
    return "next"


def can_start(count: int, approved: bool, supported: bool) -> bool:
    """Only an explicitly approved, supported plan of bounded length may start."""
    return type(count) is int and 1 <= count <= 8 and approved is True and supported is True


def build_plan(raw: object, source: str = "direct") -> Plan:
    """Validate every step and take a detached snapshot of the requested plan."""
    if (not isinstance(source, str) or source not in ("direct", "model")
            or not isinstance(raw, list) or not 1 <= len(raw) <= 8):
        raise ValueError("A supported plan of one to eight steps is required.")
    steps = []
    for item in raw:
        if (not isinstance(item, dict) or set(item) != {"name", "args"}
                or not isinstance(item["name"], str)):
            raise ValueError("Invalid desktop step.")
        proposal = action_policy.review_desktop_step(item["name"], item["args"], source)
        if proposal is None:
            raise ValueError("Unsupported desktop step or target.")
        args = proposal.args
        if proposal.name == "open_app":
            target = args["app"]
            expected = "The requested application is available."
        elif proposal.name == "verify_window":
            target = args["name"]
            expected = "Exactly one matching window is verified."
        else:
            target = f'{args["window"]} · {args["field"]}'
            expected = "The reviewed empty editable field contains the draft."
            # A draft must refer to the immediately preceding verified window.
            if (not steps or steps[-1].name != "verify_window"
                    or steps[-1].argument("name") != args["window"]):
                raise ValueError("Verify the exact window immediately before drafting.")
        steps.append(Step(proposal.name, tuple(args.items()), target, expected, proposal.preview))
    frozen = tuple(steps)
    preview = "\n".join(f"{index}. {step.preview}\n   Target: {step.target}\n   Expected: {step.expected}"
                        for index, step in enumerate(frozen, 1))
    return Plan(source, frozen, preview)
