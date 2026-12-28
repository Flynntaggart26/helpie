"""Bounded exact arithmetic and real polynomial equations for teaching cards."""
from __future__ import annotations

import math
import re
from fractions import Fraction

_TRANSLATE = str.maketrans({"−": "-", "–": "-", "×": "*", "·": "*", "÷": "/",
                            "²": "^2", "³": "^3", "（": "(", "）": ")"})
_PREFIX = re.compile(
    r"^(?:(?:please|lütfen)\s+)?(?:(?:can|could|would) you\s+(?:please\s+)?)?"
    r"(?:solve(?:\s+for\s+x)?(?:\s+(?:(?:the|this|the following)\s+)?(?:equation|problem))?|calculate|compute|evaluate|"
    r"what is|hesapla(?:r mısın)?|çöz(?:er misin|ebilir misin)?|coz(?:er misin)?"
    r"|çözümle)\s*[: ]\s*", re.I)
_SUFFIX = re.compile(r"\s*(?:denklemini|denklemi|eşitliğini|işlemini)?\s*"
                     r"(?:çöz(?:er misin|ebilir misin)?|coz(?:er misin)?|hesapla(?:r mısın)?)\s*$", re.I)
_TOKEN = re.compile(r"\d+(?:\.\d+)?|\.\d+|x|[()+*/^=\-]")
_ZERO = (Fraction(0), Fraction(0), Fraction(0))


class InvalidMath(ValueError):
    pass


def _bounded(poly):
    if any(max(abs(v.numerator).bit_length(), v.denominator.bit_length()) > 96 for v in poly):
        raise InvalidMath()
    return tuple(poly)


def _add(a, b, sign=1):
    return _bounded([u + sign*v for u, v in zip(a, b)])


def _mul(a, b):
    result = [Fraction(0)] * 5
    for i, u in enumerate(a):
        for j, v in enumerate(b):
            result[i+j] += u*v
    if any(result[3:]):
        raise InvalidMath()
    return _bounded(result[:3])


class Parser:
    def __init__(self, text):
        if re.search(r"\d\s+\d|\d\s+\.", text):
            raise InvalidMath()
        compact = re.sub(r"\s+", "", text)
        self.tokens = _TOKEN.findall(compact)
        if not compact or "".join(self.tokens) != compact or len(self.tokens) > 80:
            raise InvalidMath()
        self.i = 0
        self.operations = []

    def peek(self):
        return self.tokens[self.i] if self.i < len(self.tokens) else ""

    def take(self):
        token = self.peek()
        if not token:
            raise InvalidMath()
        self.i += 1
        return token

    def expression(self, depth=0):
        if depth > 12:
            raise InvalidMath()
        value = self.term(depth)
        while self.peek() in ("+", "-"):
            op = self.take()
            other = self.term(depth)
            result = _add(value, other, 1 if op == "+" else -1)
            self.record(value, op, other, result)
            value = result
        return value

    def term(self, depth):
        value = self.factor(depth)
        while self.peek() in ("*", "/", "x", "("):
            op = self.take() if self.peek() in ("*", "/") else "*"
            other = self.factor(depth)
            if op == "/":
                if other[1] or other[2] or not other[0]:
                    raise InvalidMath()
                result = _bounded([v / other[0] for v in value])
            else:
                result = _mul(value, other)
            self.record(value, op, other, result)
            value = result
        return value

    def record(self, left, op, right, result):
        if not any((*left[1:], *right[1:], *result[1:])) and len(self.operations) < 80:
            self.operations.append((left[0], op, right[0], result[0]))

    def factor(self, depth):
        sign = 1
        while self.peek() in ("+", "-"):
            if self.take() == "-":
                sign *= -1
        token = self.take()
        if token == "(":
            value = self.expression(depth + 1)
            if self.take() != ")":
                raise InvalidMath()
        elif token == "x":
            value = (Fraction(0), Fraction(1), Fraction(0))
        elif re.fullmatch(r"(?:\d+(?:\.\d+)?|\.\d+)", token) and len(token) <= 18:
            value = _bounded((Fraction(token), Fraction(0), Fraction(0)))
        else:
            raise InvalidMath()
        if self.peek() == "^":
            self.take()
            power = self.take()
            if power not in ("0", "1", "2"):
                raise InvalidMath()
            original = value
            if power == "0" and not any(original):
                raise InvalidMath()
            value = ((Fraction(1), Fraction(0), Fraction(0)) if power == "0"
                     else _mul(value, value) if power == "2" else value)
            if not any(original[1:]) and len(self.operations) < 80:
                self.operations.append((original[0], "^", Fraction(power), value[0]))
        return _bounded([sign*v for v in value])


def _fmt(poly):
    terms = []
    for degree in (2, 1, 0):
        value = poly[degree]
        if not value:
            continue
        magnitude = abs(value)
        variable = ("", "x", "x²")[degree]
        term = ("" if magnitude == 1 and variable else str(magnitude)) + variable
        terms.append(("-" if value < 0 else "+", term))
    if not terms:
        return "0"
    return ("-" if terms[0][0] == "-" else "") + terms[0][1] + "".join(
        f" {sign} {term}" for sign, term in terms[1:])


def _sqrt_parts(value):
    # sqrt(n/d) = sqrt(n*d)/d. Limit trial division for large coefficients.
    n, d = value.numerator, value.denominator
    rad = n*d
    root = math.isqrt(rad)
    if root*root == rad:
        return Fraction(root, d), 1
    outside, p = 1, 2
    while p*p <= rad and p <= 1000:
        while rad % (p*p) == 0:
            rad //= p*p
            outside *= p
        p += 1
    return Fraction(outside, d), rad


def _plot_zero(a, b, c):
    if not a:
        return None
    discriminant = b*b - 4*a*c
    if discriminant <= 0:
        return None
    center = float(-b / (2*a))
    radius = math.sqrt(float(discriminant)) / (2 * abs(float(a)))
    if abs(center) + radius > 4 or radius < .5:
        return None
    values = [float(a)*x*x + float(b)*x + float(c)
              for x in (-5 + 10*i/64 for i in range(65))]
    low, high = min(values), max(values)
    if high - low < 1e-9:
        return None
    pad = (high - low) * .05
    zero = (high + pad) / (high - low + 2*pad)
    return round(zero, 12) if 0 <= zero <= 1 else None


def _solve(expression):
    parser = Parser(expression)
    left = parser.expression()
    has_equal = parser.peek() == "="
    right = _ZERO
    if has_equal:
        parser.take()
        right = parser.expression()
    if parser.peek() or (not has_equal and any(left[1:])):
        raise InvalidMath()
    poly = _add(left, right, -1)
    c, b, a = poly
    steps = []

    def step(equation, why):
        steps.append({"equation": equation, "why": why})

    if not has_equal:
        answer = str(c)
        step(expression.replace("*", " × "), "Apply the order of operations using exact fractions.")
        symbols = {"*": "×", "/": "÷", "+": "+", "-": "−", "^": "^"}
        reasons = {"*": "Multiply.", "/": "Divide.", "+": "Add.", "-": "Subtract.",
                   "^": "Apply the power."}
        for left_value, op, right_value, result in parser.operations[:6]:
            step(f"({left_value}) {symbols[op]} ({right_value}) = {result}", reasons[op])
        if len(parser.operations) > 6:
            step(answer, "Simplify the remaining operations.")
        if parser.operations:
            u, op, v, result = parser.operations[-1]
            if result != c:
                check = f"Check the outer sign. Negating {result} gives {c}."
            elif op == "*" and (not u or not v):
                check = "A product with a zero factor is zero."
            elif op == "^":
                check = f"Check the power by multiplying or using the zero-power rule. The result is {result}."
            else:
                inverse = {"+": "-", "-": "+", "*": "÷", "/": "×"}[op]
                check = f"Check the last operation by reversing it: ({result}) {inverse} ({v}) = {u}."
        else:
            check = "The exact result is " + answer + "."
    else:
        step(_fmt(left) + " = " + _fmt(right), "Collect like terms on each side.")
        step(_fmt(poly) + " = 0", "Subtract the right side from both sides.")
        if "x" not in expression:
            answer = "True" if left[0] == right[0] else "False"
            step(answer, "Compare the exact values on both sides.")
            check = f"The left side is {left[0]} and the right side is {right[0]}."
        elif not a and not b:
            answer = "All real numbers" if not c else "No solution"
            step(("0 = 0" if not c else str(c) + " = 0"),
                 "Both sides agree for every x." if not c else "A nonzero constant cannot equal zero.")
            check = "The reduced equation is an identity." if not c else "The reduced equation is a contradiction."
        elif not a:
            root = -c/b
            answer = "x = " + str(root)
            step(f"{b}x = {-c}", "Move the constant to the other side.")
            step(answer, "Divide both sides by the coefficient of x.")
            left_value = sum(v*root**i for i, v in enumerate(left))
            right_value = sum(v*root**i for i, v in enumerate(right))
            check = f"Substituting x = {root} gives {left_value} = {right_value}."
            if left_value != right_value:
                raise InvalidMath()
        else:
            disc = b*b - 4*a*c
            step(f"Δ = ({b})² − 4({a})({c}) = {disc}", "Find the discriminant.")
            if disc < 0:
                answer = "No real solutions"
                step(answer, "A negative discriminant has no real square root.")
                check = "The discriminant is negative."
            else:
                factor, rad = _sqrt_parts(disc)
                if rad == 1:
                    roots = sorted(set(((-b-factor)/(2*a), (-b+factor)/(2*a))))
                    answer = "x = " + ", ".join(map(str, roots))
                    if any(a*r*r + b*r + c for r in roots):
                        raise InvalidMath()
                    values = []
                    for root in roots:
                        lval = sum(v*root**i for i, v in enumerate(left))
                        rval = sum(v*root**i for i, v in enumerate(right))
                        values.append(f"x = {root}: {lval} = {rval}")
                    check = "Substitution gives " + " and ".join(values) + "."
                else:
                    numerator = f"√{rad}" if factor == 1 else f"{factor}√{rad}"
                    answer = f"x = ({-b} ± {numerator})/({2*a})"
                    check = "The roots satisfy the quadratic formula and the reduced equation."
                step(answer, "Apply x = (−b ± √Δ) / (2a).")
    lesson = {"kind": "math_lesson", "expression": expression, "steps": steps,
              "answer": answer, "check": check}
    zero = _plot_zero(a, b, c) if has_equal else None
    if zero is not None:
        lesson["plot_zero_y"] = zero
    return lesson


def solve_request(text):
    if not isinstance(text, str) or not 1 <= len(text) <= 240:
        return None
    value = text.strip().rstrip("?!").strip()
    prefix = _PREFIX.match(value)
    if prefix:
        value = value[prefix.end():].strip()
        value = re.sub(r"\s+(?:please|lütfen|for x)$", "", value, flags=re.I).strip()
    suffix = _SUFFIX.search(value)
    if suffix:
        value = value[:suffix.start()].strip()
    if len(value) > 1 and value.endswith(".") and value[-2].isdigit():
        value = value[:-1].strip()
    value = re.sub(r"(?<=\d),(?=\d)", ".", value)
    value = value.translate(_TRANSLATE).lower()
    if not re.search(r"[=+*/^()\-]", value) or not re.search(r"\d|x", value):
        return None
    try:
        return _solve(value)
    except (InvalidMath, ValueError, ZeroDivisionError, OverflowError, RecursionError):
        return None


def is_math_attempt(text):
    """Identify a rejected math request without intercepting ordinary conversation."""
    if not isinstance(text, str) or len(text) > 300:
        return False
    value = text.strip().translate(_TRANSLATE).lower()
    if re.search(r"\b(?:screen|display|ekran\w*)\b", value):
        return False
    prefix = _PREFIX.match(value)
    if prefix:
        value = value[prefix.end():].strip()
        return bool(re.match(r"(?:[\d.(+\-]|x(?=\s*[=+*/^\-²]))", value)
                    and re.search(r"[=+*/^()\-]", value))
    if re.match(r"^[\d\s.x,()+*/^\-]+=", value):
        return True
    return bool(re.fullmatch(r"[\d\s.x,()+*/^=\-]+[?!]?", value)
                and re.search(r"[=+*/^()\-]", value))


def validate_lesson(value):
    if not isinstance(value, dict) or value.get("kind") != "math_lesson":
        return None
    if "geometry_request" in value:
        from geometry_steps import solve_lesson
        request = value["geometry_request"]
        solved = solve_lesson(request) if isinstance(request, str) else None
        rebuilt = solved[0] if solved else None
        if rebuilt is not None and "teaching_v1" in value:
            from teaching_profile import present
            rebuilt = present(rebuilt, value["teaching_v1"])
        return rebuilt if rebuilt is not None and rebuilt == value else None
    expression = value.get("expression")
    if not isinstance(expression, str) or len(expression) > 240:
        return None
    rebuilt = solve_request(expression)
    if rebuilt is not None and "teaching_v1" in value:
        from teaching_profile import present
        rebuilt = present(rebuilt, value["teaching_v1"])
    return rebuilt if rebuilt is not None and rebuilt == value else None


def lesson_text(lesson):
    if "geometry_request" in lesson:
        return ("\n".join(f"{s['equation']} — {s['why']}" for s in lesson["steps"])
                + f"\nArea = {lesson['answer']} {lesson['area_unit']}"
                + "\nCheck: " + lesson["check"])
    return ("\n".join(f"{s['equation']} — {s['why']}" for s in lesson["steps"])
            + "\nAnswer: " + lesson["answer"] + "\nCheck: " + lesson["check"])


def graph_expression(lesson):
    """Return the reduced quadratic as an explicit graph expression when useful."""
    try:
        parser = Parser(lesson["expression"])
        left = parser.expression()
        if parser.take() != "=":
            return None
        right = parser.expression()
        c, b, a = _add(left, right, -1)
        if not a or parser.peek():
            return None
        if "plot_zero_y" not in lesson:
            return None
        result = f"({a})*x^2+({b})*x+({c})"
        return result if len(result) <= 96 else None
    except (KeyError, TypeError, InvalidMath):
        return None


def screen_transcription(answer):
    """Remove an optional complete transcription line from untrusted vision text."""
    if not isinstance(answer, str):
        return answer, None
    lines = answer.splitlines(keepends=True)
    marked = [line for line in lines if line.lstrip().startswith("[[HELPIE_MATH]]")]
    if not marked:
        return answer, None
    cleaned = "".join(line for line in lines if line not in marked).strip()
    if len(marked) != 1:
        return cleaned, None
    expression = marked[0].strip()[len("[[HELPIE_MATH]]"):].strip().translate(_TRANSLATE).lower()
    if not re.fullmatch(r"[0-9x.,()+*/^=\-\s]{1,240}", expression):
        return cleaned, None
    return cleaned, solve_request(expression)


def solve_focused(candidates, allowed):
    """Solve only a single explicitly selected, complete transcription."""
    from focus_question import choose
    expression = choose(candidates, allowed)
    return solve_request(expression) if expression else None
