"""Presentation preferences for locally verified math lessons."""
from __future__ import annotations

_OPTIONS = {
    "level": ("standard", "beginner", "advanced"),
    "detail": ("guided", "brief"),
    "paper": ("lined", "sticky"),
    "motion": ("system", "reduced"),
}


def normalize(raw: dict) -> dict:
    """Return only known, valid preferences without changing the input."""
    raw = raw if isinstance(raw, dict) else {}
    return {key: raw[key] if isinstance(raw.get(key), str) and raw[key] in values else values[0]
            for key, values in _OPTIONS.items()}


_BEGINNER = {
    "The legs meet at a right angle. Use one as the base and the other as its height.": "The legs are the two sides that meet at 90 degrees. One is the base and the other is the perpendicular height.",
    "The altitude from C meets the hypotenuse AB at a right angle.": "The hypotenuse is the side opposite the right angle. The altitude meets it at 90 degrees.",
    "A right triangle is half a rectangle with the same perpendicular sides.": "Two matching right triangles make a rectangle. Multiply the base by the height, then divide by two.",
    "Collect like terms on each side.": "Like terms have the same variable and power. Collect them on each side.",
    "Subtract the right side from both sides.": "Subtract the same amount from each side to keep the equation balanced.",
    "Move the constant to the other side.": "A constant is a number without x. Use the opposite operation on both sides to keep the equation balanced.",
    "Divide both sides by the coefficient of x.": "The coefficient is the number multiplying x. Divide both sides by it to leave x alone.",
    "Apply the order of operations using exact fractions.": "Use parentheses, powers, multiplication and division, then addition and subtraction. Keep fractions exact.",
    "Find the discriminant.": "The discriminant is b² − 4ac. It tells us how many real roots there are.",
    "Apply x = (−b ± √Δ) / (2a).": "Use the quadratic formula. The ± sign means calculate once with plus and once with minus.",
}

_ADVANCED = {
    "The legs meet at a right angle. Use one as the base and the other as its height.": "Use the perpendicular legs as base and height.",
    "The altitude from C meets the hypotenuse AB at a right angle.": "The altitude is the perpendicular projection onto AB.",
    "A right triangle is half a rectangle with the same perpendicular sides.": "Apply A = ab/2.",
    "Collect like terms on each side.": "Collect terms.",
    "Subtract the right side from both sides.": "Reduce to zero.",
    "Move the constant to the other side.": "Isolate the variable term.",
    "Divide both sides by the coefficient of x.": "Divide by the nonzero coefficient.",
    "Apply the order of operations using exact fractions.": "Evaluate exactly.",
    "Find the discriminant.": "Compute Δ = b² − 4ac.",
    "Apply x = (−b ± √Δ) / (2a).": "Apply the quadratic formula.",
}

_BEGINNER_BRIEF = {
    "The legs meet at a right angle. Use one as the base and the other as its height.": "Use the two perpendicular legs as base and height.",
    "The altitude from C meets the hypotenuse AB at a right angle.": "The altitude meets the opposite side at 90 degrees.",
    "A right triangle is half a rectangle with the same perpendicular sides.": "Multiply the legs and halve the result.",
    "Collect like terms on each side.": "Combine terms with the same variable and power.",
    "Subtract the right side from both sides.": "Subtract equally to keep both sides balanced.",
    "Move the constant to the other side.": "Undo the number without x on both sides to keep them balanced.",
    "Divide both sides by the coefficient of x.": "Divide by the number multiplying x.",
    "Apply the order of operations using exact fractions.": "Follow operation order and keep fractions exact.",
    "Find the discriminant.": "Compute b² − 4ac to count real roots.",
    "Apply x = (−b ± √Δ) / (2a).": "Use the quadratic formula with plus and minus.",
}

_BRIEF = {
    "The legs meet at a right angle. Use one as the base and the other as its height.": "Take the legs as base and height.",
    "The altitude from C meets the hypotenuse AB at a right angle.": "Project C onto AB.",
    "A right triangle is half a rectangle with the same perpendicular sides.": "Use A = ab/2.",
    "Collect like terms on each side.": "Collect like terms.",
    "Subtract the right side from both sides.": "Subtract the right side.",
    "Move the constant to the other side.": "Isolate the variable term.",
    "Divide both sides by the coefficient of x.": "Divide by the coefficient.",
    "Apply the order of operations using exact fractions.": "Evaluate exactly.",
    "Find the discriminant.": "Compute b² − 4ac.",
    "Apply x = (−b ± √Δ) / (2a).": "Apply the quadratic formula.",
}


def present(lesson: dict, raw: dict) -> dict:
    """Adapt explanations while preserving every equation, answer and check."""
    profile = normalize(raw)
    level, detail = profile["level"], profile["detail"]
    if level == "standard" and detail == "guided":
        return lesson
    if level == "beginner":
        explanations = _BEGINNER if detail == "guided" else _BEGINNER_BRIEF
    else:
        explanations = _ADVANCED if level == "advanced" and detail == "guided" else _BRIEF
    steps = []
    for step in lesson["steps"]:
        why = explanations.get(step["why"], step["why"])
        steps.append(dict(step, why=why))
    # Store only presentation fields so saved lessons can be rebuilt and checked.
    return dict(lesson, steps=steps, teaching_v1={"level": level, "detail": detail})
