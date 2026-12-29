"""Strict declarative scenes for local paper cards."""
from __future__ import annotations

import json
import math
import re

if __package__:
    from . import scene_budget
else:
    import scene_budget

MAX_SCENE_BYTES = 2 * 1024 * 1024
_KINDS = {"ellipsoid", "box", "cone", "fin", "cylinder", "torus", "pyramid"}
_UNSAFE = re.compile(r"[\x00-\x1f\x7f-\x9f\u200e\u200f\u202a-\u202e\u2066-\u2069]|"
                     r"(?:[a-z][a-z0-9+.-]*://|(?:javascript|data|file):|www\.)", re.I)


def _number(value, low, high):
    if type(value) not in (int, float):
        raise ValueError("Invalid scene number.")
    try:
        value = float(value)
    except OverflowError as exc:
        raise ValueError("Invalid scene number.") from exc
    if not math.isfinite(value) or not low <= value <= high:
        raise ValueError("Scene number is out of range.")
    return value


def _vector(value, low, high):
    if not isinstance(value, list) or len(value) != 3:
        raise ValueError("Invalid scene vector.")
    return [_number(n, low, high) for n in value]


def _color(value):
    if not isinstance(value, str) or not re.fullmatch(r"#[0-9a-fA-F]{6}", value):
        raise ValueError("Invalid drawing color.")
    return value.lower()


def _step(value):
    if type(value) is not int or not 0 <= value <= 31:
        raise ValueError("Invalid drawing step.")
    return value


def validate_diagram(diagram):
    """Accept bounded drawing data only. Coordinates are relative to the paper."""
    if (not isinstance(diagram, dict) or set(diagram) != {"version", "shapes", "labels"}
            or type(diagram["version"]) is not int or diagram["version"] != 1):
        raise ValueError("Invalid diagram.")
    shapes, labels = diagram["shapes"], diagram["labels"]
    if not isinstance(shapes, list) or not 1 <= len(shapes) <= 96:
        raise ValueError("Invalid diagram shapes.")
    if not isinstance(labels, list) or len(labels) > 64:
        raise ValueError("Invalid diagram labels.")
    result = {"version": 1, "shapes": [], "labels": []}
    for shape in shapes:
        if not isinstance(shape, dict) or not isinstance(shape.get("kind"), str):
            raise ValueError("Invalid diagram shape.")
        kind = shape["kind"]
        fields = set(shape) - {"step"}
        step = _step(shape.get("step", 0))
        if kind in {"rect", "ellipse"}:
            if fields != {"kind", "x", "y", "width", "height", "color", "fill"}:
                raise ValueError("Invalid diagram shape.")
            x, y = _number(shape["x"], 0, 1), _number(shape["y"], 0, 1)
            w, h = _number(shape["width"], .001, 1), _number(shape["height"], .001, 1)
            if x + w > 1 or y + h > 1:
                raise ValueError("Diagram shape outside paper.")
            clean = {"kind": kind, "x": x, "y": y, "width": w, "height": h,
                     "color": _color(shape["color"]), "fill": _color(shape["fill"])}
        elif kind in {"line", "arrow", "curve", "polygon"}:
            required = {"kind", "points", "color"} | ({"fill"} if kind == "polygon" else set())
            if kind == "line" and "dashed" in fields:
                if type(shape["dashed"]) is not bool:
                    raise ValueError("Invalid drawing dash.")
                fields.remove("dashed")
            if fields != required or not isinstance(shape["points"], list):
                raise ValueError("Invalid diagram path.")
            n = len(shape["points"])
            if ((kind in {"line", "arrow"} and n != 2) or (kind == "curve" and n not in {3, 4})
                    or (kind == "polygon" and not 3 <= n <= 12)):
                raise ValueError("Invalid diagram path length.")
            points = []
            for point in shape["points"]:
                if not isinstance(point, list) or len(point) != 2:
                    raise ValueError("Invalid diagram point.")
                points.append([_number(v, 0, 1) for v in point])
            clean = {"kind": kind, "points": points, "color": _color(shape["color"])}
            if kind == "polygon":
                clean["fill"] = _color(shape["fill"])
            if kind == "line" and shape.get("dashed"):
                clean["dashed"] = True
        else:
            raise ValueError("Unknown diagram shape.")
        clean["step"] = step
        result["shapes"].append(clean)
    for label in labels:
        if (not isinstance(label, dict) or set(label) - {"step"} != {"text", "x", "y", "color"}
                or not isinstance(label["text"], str) or not 1 <= len(label["text"]) <= 100
                or not label["text"].strip() or _UNSAFE.search(label["text"])
                or re.search(r"[a-z]:[\\\\/]|(?:^|\s)(?:/|\\\\)|[<>]", label["text"], re.I)):
            raise ValueError("Invalid diagram label.")
        result["labels"].append({"text": label["text"], "x": _number(label["x"], 0, 1),
                                 "y": _number(label["y"], 0, 1), "color": _color(label["color"]),
                                 "step": _step(label.get("step", 0))})
    return result


def water_cycle_diagram():
    """A local example of a labeled process diagram."""
    blue, ink = "#3984af", "#24465c"
    shapes = [
        {"kind": "ellipse", "x": .08, "y": .72, "width": .84, "height": .17,
         "color": blue, "fill": "#a8d9ed"},
        {"kind": "ellipse", "x": .40, "y": .15, "width": .34, "height": .16,
         "color": "#66889c", "fill": "#dce9f0"},
        {"kind": "ellipse", "x": .47, "y": .10, "width": .18, "height": .15,
         "color": "#66889c", "fill": "#dce9f0"},
        {"kind": "arrow", "points": [[.22, .68], [.40, .30]], "color": blue},
        {"kind": "arrow", "points": [[.71, .34], [.81, .68]], "color": blue},
        {"kind": "curve", "points": [[.75, .70], [.53, .58], [.38, .73]], "color": blue},
    ]
    labels = [{"text": text, "x": x, "y": y, "color": ink} for text, x, y in (
        ("Evaporation", .08, .44), ("Condensation", .40, .06),
        ("Precipitation", .72, .47), ("Collection", .44, .82))]
    return validate_diagram({"version": 1, "shapes": shapes, "labels": labels})


def schematic_diagram(subject):
    """Small, explicitly schematic 2D views for subjects with no safe 3D model."""
    ink, accent, fill = "#24465c", "#3984af", "#dce9f0"
    shapes, labels = [], []

    def path(kind, points, color=ink):
        shapes.append({"kind": kind, "points": points, "color": color})

    def label(text, x, y):
        labels.append({"text": text, "x": x, "y": y, "color": ink})

    if subject == "cone":
        shapes.append({"kind": "ellipse", "x": .23, "y": .70, "width": .54, "height": .16,
                       "color": accent, "fill": fill})
        path("line", [[.23, .78], [.5, .13]])
        path("line", [[.5, .13], [.77, .78]])
        shapes.append({"kind": "line", "points": [[.5, .13], [.5, .78]], "color": accent, "dashed": True})
        label("Apex", .53, .12)
        label("Height", .52, .44)
        label("Circular base", .40, .92)
    elif subject == "atom":
        # Elliptical orbital paths are illustrative, not electron trajectories.
        for angle in (0, math.pi / 3, -math.pi / 3):
            def point(t, dx=0, dy=0):
                x, y = .34 * (math.cos(t) + dx), .13 * (math.sin(t) + dy)
                return [.5 + x * math.cos(angle) - y * math.sin(angle),
                        .5 + x * math.sin(angle) + y * math.cos(angle)]
            for i in range(4):
                a, b = i * math.pi / 2, (i + 1) * math.pi / 2
                k = 4 / 3 * math.tan((b - a) / 4)
                path("curve", [point(a), point(a, -k * math.sin(a), k * math.cos(a)),
                               point(b, k * math.sin(b), -k * math.cos(b)), point(b)], accent)
        shapes.append({"kind": "ellipse", "x": .46, "y": .46, "width": .08, "height": .08,
                       "color": ink, "fill": fill})
        label("Nucleus", .54, .54)
        label("Illustrative orbitals", .08, .92)
    elif subject == "heart":
        for x, y, color in ((.13, .22, accent), (.13, .55, accent),
                            (.56, .22, "#b64b53"), (.56, .55, "#b64b53")):
            shapes.append({"kind": "rect", "x": x, "y": y, "width": .30, "height": .19,
                           "color": color, "fill": fill})
        path("arrow", [[.28, .42], [.28, .54]], accent)
        path("arrow", [[.71, .42], [.71, .54]], "#b64b53")
        label("Right atrium", .17, .32)
        label("Right ventricle", .14, .65)
        label("Left atrium", .60, .32)
        label("Left ventricle", .58, .65)
    else:
        return None
    return validate_diagram({"version": 1, "shapes": shapes, "labels": labels})


def validate_scene(scene):
    try:
        size = len(json.dumps(scene, ensure_ascii=False, allow_nan=False).encode("utf-8"))
    except (TypeError, ValueError, OverflowError, RecursionError, UnicodeError) as exc:
        raise ValueError("Invalid scene.") from exc
    required = {"version", "primitives", "labels", "camera"}
    if (size > MAX_SCENE_BYTES or not isinstance(scene, dict)
            or not required <= set(scene) <= required | {"schematic"}):
        raise ValueError("Invalid scene.")
    if "schematic" in scene and type(scene["schematic"]) is not bool:
        raise ValueError("Invalid scene description.")
    if type(scene["version"]) is not int or scene["version"] != 1:
        raise ValueError("Unsupported scene version.")
    primitives, labels, camera = scene["primitives"], scene["labels"], scene["camera"]
    if not isinstance(primitives, list) or not 1 <= len(primitives) <= 64:
        raise ValueError("A scene needs 1 to 64 primitives.")
    if not scene_budget.fits_mesh_budget(primitives, labels):
        raise ValueError("Scene exceeds the rendering budget or contains an unknown part.")
    if not isinstance(camera, dict) or set(camera) != {"yaw", "pitch", "zoom"}:
        raise ValueError("Invalid scene camera.")
    clean = {"version": 1, "primitives": [], "labels": [], "camera": {
        "yaw": _number(camera["yaw"], -math.pi, math.pi),
        "pitch": _number(camera["pitch"], -1.4, 1.4),
        "zoom": _number(camera["zoom"], .5, 2)}}
    if "schematic" in scene:
        clean["schematic"] = scene["schematic"]
    parts = {}
    linked = any(isinstance(p, dict) and "id" in p for p in primitives)
    vertices = 0
    geometry = set()
    for p in primitives:
        if (not isinstance(p, dict) or set(p) != ({"kind", "position", "scale", "rotation", "color"} |
                                                  ({"id"} if linked else set()))
                or not isinstance(p["kind"], str) or p["kind"] not in _KINDS
                or not isinstance(p["color"], str) or not re.fullmatch(r"#[0-9a-fA-F]{6}", p["color"])):
            raise ValueError("Invalid scene primitive.")
        item = {"kind": p["kind"], "position": _vector(p["position"], -10, 10),
            "scale": _vector(p["scale"], .01, 10), "rotation": _vector(p["rotation"], -math.pi, math.pi),
            "color": p["color"].lower()}
        signature = (item["kind"], *(tuple(item[k]) for k in ("position", "scale", "rotation")))
        if signature in geometry:
            raise ValueError("Duplicate scene part.")
        geometry.add(signature)
        vertices += scene_budget.VERTICES[item["kind"]]
        if not scene_budget.fits(len(primitives), len(labels), vertices):
            raise ValueError("Scene exceeds the rendering budget.")
        if linked:
            identifier = p["id"]
            if not isinstance(identifier, str) or not re.fullmatch(r"[a-zA-Z][a-zA-Z0-9_-]{0,31}", identifier) or identifier in parts:
                raise ValueError("Invalid or duplicate scene part ID.")
            item["id"] = identifier
            parts[identifier] = item
        clean["primitives"].append(item)
    for label in labels:
        if (not isinstance(label, dict) or set(label) != ({"text", "position"} | ({"part"} if linked else set()))
                or not isinstance(label["text"], str) or not 1 <= len(label["text"]) <= 256
                or not label["text"].strip() or _UNSAFE.search(label["text"])
                or re.search(r"[a-z]:[\\/]|(?:^|\s)(?:/|\\\\)|[<>`]", label["text"], re.I)):
            raise ValueError("Invalid scene label.")
        item = {"text": label["text"], "position": _vector(label["position"], -10, 10)}
        if linked:
            part = label["part"]
            if not isinstance(part, str) or part not in parts or _part_distance(item["position"], parts[part]) > .2:
                raise ValueError("Label is not attached to a scene part.")
            item["part"] = part
        clean["labels"].append(item)
    return clean


def _part_distance(position, part):
    """Distance outside the rotated part's bounding box, in scene units."""
    x, y, z = (a - b for a, b in zip(position, part["position"]))
    rx, ry, rz = part["rotation"]
    c, s = math.cos(rz), math.sin(rz)
    x, y = x*c + y*s, -x*s + y*c
    c, s = math.cos(ry), math.sin(ry)
    x, z = x*c - z*s, x*s + z*c
    c, s = math.cos(rx), math.sin(rx)
    y, z = y*c + z*s, -y*s + z*c
    return math.hypot(*(max(0, abs(v) - scale) for v, scale in zip((x, y, z), part["scale"])))


def validate_model_scene(scene):
    """Attach legacy proposals to their nearest part and mark all models schematic."""
    clean = validate_scene(scene)
    if not clean["labels"]:
        raise ValueError("A model needs at least one attached label.")
    if "id" not in clean["primitives"][0]:
        for i, part in enumerate(clean["primitives"]):
            part["id"] = f"part{i + 1}"
        for label in clean["labels"]:
            part = min(clean["primitives"], key=lambda p: _part_distance(label["position"], p))
            label["part"] = part["id"]
    clean["schematic"] = True
    return validate_scene(clean)


_SUBJECT_LABELS = {
    "atom": r"\b(?:atom|atomic|nucleus|protons?|neutrons?|electrons?|orbitals?)\b",
    "cone": r"\b(?:cone|apex|slant)\b",
    "heart": r"\b(?:heart|atrium|atria|ventricles?|aorta|valves?)\b",
    "shark": r"\b(?:shark|dorsal fin|pectoral fin|gill slits|caudal fin)\b",
}
_SUBJECT_NAMES = {
    "atom": r"\b(?:atom|atomic)\b",
    "cone": r"\bcone\b",
    "heart": r"\bheart\b",
    "shark": r"\bshark\b",
}


def checked_scene(payload: dict, subject: str) -> dict | None:
    """Validate a model proposal and check known subjects against its labels."""
    try:
        scene = validate_model_scene(payload)
    except (ValueError, TypeError, OverflowError, RecursionError, UnicodeError):
        return None
    subject = subject.strip().casefold() if isinstance(subject, str) else ""
    if subject in _SUBJECT_LABELS:
        labels = "\n".join(label["text"] for label in scene["labels"])
        if not re.search(_SUBJECT_LABELS[subject], labels, re.I):
            return None
        if any(re.search(pattern, labels, re.I) for name, pattern in _SUBJECT_NAMES.items() if name != subject):
            return None
    return scene


def shark_scene():
    """A locally authored educational illustration, with the head toward the left."""
    def p(kind, pos, scale, color, rotation=None):
        return {"kind": kind, "position": pos, "scale": scale,
                "rotation": rotation or [0, 0, 0], "color": color}
    blue, dark, belly = "#547f98", "#355c77", "#c2d2d7"
    primitives = [
        p("ellipsoid", [-.45, 0, 0], [2.15, .73, .65], blue),
        p("ellipsoid", [-.65, -.30, 0], [1.86, .43, .55], belly),
        p("ellipsoid", [1.35, .02, 0], [1.15, .39, .35], blue, [0, 0, -.04]),
        p("ellipsoid", [2.13, .03, 0], [.49, .22, .20], dark),
        p("fin", [-.05, .82, 0], [1.0, 1.12, .13], dark, [0, 0, -.12]),
        p("fin", [1.65, .38, 0], [.43, .42, .09], dark),
        p("fin", [2.5, .20, 0], [.83, 1.13, .12], blue, [0, 0, -.36]),
        p("fin", [2.52, -.12, 0], [.66, .85, .11], dark, [0, 0, 2.7]),
        p("fin", [-.65, -.32, .51], [1.0, .88, .12], dark, [.85, 0, 2.55]),
        p("fin", [-.65, -.32, -.51], [1.0, .88, .12], dark, [-.85, 0, 2.55]),
        p("ellipsoid", [-2.02, .15, .46], [.14, .14, .10], "#152b3a"),
        p("ellipsoid", [-2.02, .15, -.46], [.14, .14, .10], "#152b3a"),
    ]
    for z in (-.55, .55):
        for x in (-1.52, -1.33, -1.14):
            primitives.append(p("ellipsoid", [x, .03, z], [.025, .22, .035], dark, [0, 0, -.22]))
    scene = {"version": 1, "schematic": True, "primitives": primitives, "camera": {
        "yaw": -.24, "pitch": .18, "zoom": .9}, "labels": [
        {"text": "Dorsal fin", "position": [-.25, 1.55, 0]},
        {"text": "Gill slits", "position": [-1.32, .18, .62]},
        {"text": "Pectoral fin", "position": [-.9, -.92, .85]},
        {"text": "Caudal fin", "position": [2.9, .8, 0]},
        {"text": "Eye", "position": [-2.02, .15, .55]},
    ]}
    for i, part in enumerate(primitives):
        part["id"] = f"part{i + 1}"
    for label, index in zip(scene["labels"], (4, 16, 8, 6, 10)):
        label["part"] = primitives[index]["id"]
    return validate_scene(scene)
