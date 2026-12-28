"""Local, bounded geometry lessons for the paper renderer."""
from __future__ import annotations

import math
import re
from fractions import Fraction

import math_teaching
from note_scene import validate_diagram


def altitude(a: tuple, b: tuple, c: tuple) -> tuple | None:
    """Project C onto the infinite line AB. A coincident base has no line."""
    try:
        if any(len(p) != 2 or any(type(v) not in (int, float) or not math.isfinite(v)
                                  for v in p) for p in (a, b, c)):
            return None
        dx, dy = b[0] - a[0], b[1] - a[1]
        denominator = dx * dx + dy * dy
        if not denominator or not math.isfinite(denominator):
            return None
        t = ((c[0] - a[0]) * dx + (c[1] - a[1]) * dy) / denominator
        foot = (a[0] + t * dx, a[1] + t * dy)
        return foot if all(math.isfinite(v) for v in foot) else None
    except (TypeError, OverflowError, ZeroDivisionError):
        return None


def triangle_diagram(a: tuple, b: tuple, c: tuple, lengths=()) -> dict | None:
    """Draw a triangle and its altitude, including an exterior base extension."""
    foot = altitude(a, b, c)
    if foot is None or a == c or b == c:
        return None
    dx, dy = b[0] - a[0], b[1] - a[1]
    t = ((c[0] - a[0]) * dx + (c[1] - a[1]) * dy) / (dx * dx + dy * dy)
    if abs((c[0] - a[0]) * dy - (c[1] - a[1]) * dx) < 1e-12:
        return None
    points = (a, b, c, foot)
    xmin, xmax = min(p[0] for p in points), max(p[0] for p in points)
    ymin, ymax = min(p[1] for p in points), max(p[1] for p in points)
    scale = .60 / max(xmax - xmin, ymax - ymin)
    cx, cy = (xmin + xmax) / 2, (ymin + ymax) / 2

    def paper(p):
        return [round(.5 + (p[0] - cx) * scale, 6), round(.5 - (p[1] - cy) * scale, 6)]

    ink, accent, muted = "#24465c", "#3984af", "#61788a"
    pa, pb, pc, pf = map(paper, points)
    if len({tuple(p) for p in (pa, pb, pc)}) < 3 or pc == pf:
        return None
    shapes = [{"kind": "polygon", "points": [pa, pb, pc], "color": ink,
               "fill": "#e5f2f7", "step": 0}]
    if t < 0 or t > 1:
        shapes.append({"kind": "line", "points": [pa if t < 0 else pb, pf],
                       "color": muted, "dashed": True, "step": 1})
    shapes.append({"kind": "line", "points": [pc, pf], "color": accent,
                   "dashed": True, "step": 1})
    # Mark the perpendicular at the foot on the side toward B, or A at B.
    base_length, height = math.hypot(dx, dy), math.hypot(c[0] - foot[0], c[1] - foot[1])
    size = min(base_length, height) * .09
    direction = -1 if t >= 1 else 1
    along = (direction * dx / base_length * size, direction * dy / base_length * size)
    up = ((c[0] - foot[0]) / height * size, (c[1] - foot[1]) / height * size)
    p = (foot[0] + along[0], foot[1] + along[1])
    q = (foot[0] + up[0], foot[1] + up[1])
    r = (p[0] + up[0], p[1] + up[1])
    for start, end in ((p, r), (r, q)):
        shapes.append({"kind": "line", "points": [paper(start), paper(end)],
                       "color": accent, "step": 1})
    # Draw a right-angle mark at C when the two incident sides are perpendicular.
    u, v = (a[0] - c[0], a[1] - c[1]), (b[0] - c[0], b[1] - c[1])
    lu, lv = math.hypot(*u), math.hypot(*v)
    if lu and lv and abs(u[0] * v[0] + u[1] * v[1]) <= 1e-9 * lu * lv:
        size = min(lu, lv) * .12
        p = (c[0] + size * u[0] / lu, c[1] + size * u[1] / lu)
        q = (c[0] + size * v[0] / lv, c[1] + size * v[1] / lv)
        r = (p[0] + q[0] - c[0], p[1] + q[1] - c[1])
        for start, end in ((p, r), (r, q)):
            shapes.append({"kind": "line", "points": [paper(start), paper(end)],
                           "color": ink, "step": 1})
    # A short quadratic arc at A shows the interior angle.
    au, av = (b[0] - a[0], b[1] - a[1]), (c[0] - a[0], c[1] - a[1])
    l1, l2 = math.hypot(*au), math.hypot(*av)
    radius = min(l1, l2) * .16
    p = (a[0] + radius * au[0] / l1, a[1] + radius * au[1] / l1)
    q = (a[0] + radius * av[0] / l2, a[1] + radius * av[1] / l2)
    control = (a[0] + ((p[0] + q[0]) / 2 - a[0]) * 1.3,
               a[1] + ((p[1] + q[1]) / 2 - a[1]) * 1.3)
    shapes.append({"kind": "curve", "points": [paper(p), paper(control), paper(q)],
                   "color": accent, "step": 1})
    labels = [{"text": name, "x": max(.03, min(.97, pos[0] + ox)),
               "y": max(.03, min(.97, pos[1] + oy)), "color": ink, "step": 0}
              for name, pos, ox, oy in (("A", pa, -.045, .04), ("B", pb, .045, -.04),
                                         ("C", pc, .045, .04))]
    for text, p, q in lengths:
        pp, qq = paper(p), paper(q)
        labels.append({"text": str(text), "x": (pp[0] + qq[0]) / 2 - .035,
                       "y": (pp[1] + qq[1]) / 2 + .045, "color": ink, "step": 1})
    return validate_diagram({"version": 1, "shapes": shapes, "labels": labels})


_NUM = r"\d{1,8}(?:[.,]\d{1,6})?"
_UNIT = r"(?:mm|cm|m|km|inches|inch|in|ft|feet)?"


def _solve_request(text: str):
    """Solve an explicit right-triangle area request with two stated legs."""
    if not isinstance(text, str) or len(text) > 240:
        return None
    normalized = text.strip().lower().translate(str.maketrans("ıİşğüöç", "iIsguoc"))
    normalized = re.sub(r"\s+", " ", normalized).strip(" .?!")
    hypotenuse = re.search(rf" and (?:a )?hypotenuse(?: of)? ({_NUM})\s*({_UNIT})$", normalized)
    if hypotenuse:
        normalized = normalized[:hypotenuse.start()]
    pair = rf"({_NUM})\s*({_UNIT})\s*(?:and|ve|,)\s*({_NUM})\s*({_UNIT})"
    patterns = (
        rf"(?:find|calculate|compute|what is|what's) (?:the )?area of (?:a |the )?right triangle "
        rf"(?:with (?:legs|perpendicular sides)(?: of)?|whose legs are) {pair}",
        rf"(?:a |the )?right triangle (?:has|with) legs {pair}(?:[.,] ?(?:what is|find|calculate) (?:its|the) area)?",
        rf"dik kenarlari {pair} olan dik ucgenin alanini (?:hesapla|bul|soyle)",
        rf"dik ucgenin dik kenarlari {pair} (?:alanini )?(?:hesapla|bul)",
        rf"dik ucgenin dik kenarlari {pair} ise alani (?:kactir|kac olur)",
    )
    match = next((m for pattern in patterns if (m := re.fullmatch(pattern, normalized))), None)
    if not match:
        return None
    x, ux, y, uy = match.groups()
    if ux and uy and ux != uy:
        return None
    a, b = Fraction(x.replace(",", ".")), Fraction(y.replace(",", "."))
    if not a or not b:
        return None
    if hypotenuse:
        h, uh = hypotenuse.groups()
        h = Fraction(h.replace(",", "."))
        if h <= 0 or h*h != a*a + b*b or (uh and (ux or uy) and uh != (ux or uy)):
            return None
        if uh and not (ux or uy):
            return None
    lesson = math_teaching.solve_request(f"({a})*({b})/2")
    if not lesson:
        return None
    # A and B lie on the hypotenuse, C is the right-angle vertex.
    pa, pb, pc = (0, 0), (float(a), float(b)), (float(a), 0)
    diagram = triangle_diagram(pa, pb, pc, [(str(a), pa, pc), (str(b), pc, pb)])
    if diagram is None:
        return None
    unit = ux or uy
    suffix = f" {unit}²" if unit else " square units"
    diagram = validate_diagram(dict(diagram, labels=[
        *diagram["labels"], {"text": f"Area = {lesson['answer']}", "x": .5, "y": .93,
                             "color": "#24465c", "step": 2},
    ]))
    answer = ("Here is triangle ABC. "
              f"The right angle is at C, and the perpendicular sides are {a} and {b}. "
              "The dashed altitude meets the hypotenuse at a right angle. "
              f"The area is {a} × {b} ÷ 2 = {lesson['answer']}{suffix}.")
    scene = {"kind": "scene2d", "scene": diagram}
    # Store a canonical request so a saved lesson can be independently rebuilt.
    canonical = f"Find the area of a right triangle with legs {x.replace(',', '.')} and {y.replace(',', '.')}"
    if unit:
        canonical = (f"Find the area of a right triangle with legs {x.replace(',', '.')} {unit}"
                     f" and {y.replace(',', '.')} {unit}")
    product = a * b
    result = lesson["answer"]
    teaching = {
        "kind": "math_lesson", "expression": f"({a})*({b})/2",
        "geometry_request": canonical,
        "area_unit": suffix.strip(),
        "steps": [
            {"equation": f"a = {a}, b = {b}",
             "why": "The legs meet at a right angle. Use one as the base and the other as its height."},
            {"equation": "h ⟂ AB", "why": "The altitude from C meets the hypotenuse AB at a right angle."},
            {"equation": f"A = a × b ÷ 2 = {a} × {b} ÷ 2 = {result}",
             "why": "A right triangle is half a rectangle with the same perpendicular sides."},
        ],
        "answer": result,
        "check": f"Doubling the area gives {result} × 2 = {product} = {a} × {b}.",
    }
    return answer, scene, teaching


def solve_request(text: str) -> tuple[str, dict] | None:
    """Return the existing geometry explanation and scene."""
    solved = _solve_request(text)
    return solved[:2] if solved else None


def solve_lesson(text: str):
    """Return a verified lesson and its corresponding scene for explicit legs."""
    solved = _solve_request(text)
    return (solved[2], solved[1]) if solved else None


def scene_for_lesson(lesson):
    """Rebuild the diagram from the verified request, never from supplied geometry."""
    if not isinstance(lesson, dict) or "geometry_request" not in lesson:
        return None
    solved = _solve_request(lesson["geometry_request"])
    return solved[1] if solved else None
