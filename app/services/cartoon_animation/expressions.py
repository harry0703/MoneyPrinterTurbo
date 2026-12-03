"""Facial expressions layered on top of an animation pose.

``EXPRESSIONS`` holds the shared set every character supports.
``CHARACTER_EXPRESSIONS`` adds accents that only make sense for one character
(for example a presenter's ``explaining`` gesture or the mascot's
``charging`` face). Keys are preset ids from ``characters.CHARACTER_PRESETS``.
"""

from __future__ import annotations

from typing import Mapping

from app.services.cartoon_animation.models import AnimationError, Pose

# Channel offsets applied on top of whatever the animation produced. Values are
# intentionally small: expressions are accents, not separate animations.
EXPRESSIONS: dict[str, dict[str, float]] = {
    "neutral": {},
    "happy": {
        "mouth_width": 0.3,
        "mouth_open": 0.25,
        "brow_raise": 0.35,
        "eye_open": -0.15,
        "blush": 0.5,
    },
    "surprised": {
        "eye_open": 0.35,
        "mouth_open": 0.55,
        "mouth_width": -0.1,
        "brow_raise": 0.8,
        "head_rotation": -4.0,
        "antenna_rotation": 12.0,
    },
    "curious": {
        "head_rotation": 9.0,
        "brow_raise": 0.4,
        "eye_open": 0.15,
        "pupil_x": 0.35,
        "mouth_width": -0.05,
    },
    "sad": {
        "brow_raise": -0.4,
        "brow_angle": -0.6,
        "mouth_width": -0.25,
        "head_rotation": 5.0,
        "eye_open": -0.2,
    },
    "determined": {
        "brow_angle": 0.7,
        "eye_open": -0.1,
        "mouth_width": -0.1,
        "body_rotation": -2.0,
    },
}


CHARACTER_EXPRESSIONS: dict[str, dict[str, dict[str, float]]] = {
    "bynnex_presenter": {
        "excited": {
            "mouth_width": 0.45,
            "mouth_open": 0.35,
            "brow_raise": 0.6,
            "blush": 0.8,
            "right_arm_rotation": -32.0,
        },
        "explaining": {
            "head_rotation": -6.0,
            "right_arm_rotation": -68.0,
            "brow_raise": 0.3,
            "mouth_width": 0.15,
        },
        "thinking": {
            "head_rotation": 8.0,
            "brow_angle": 0.5,
            "pupil_x": -0.4,
            "pupil_y": -0.3,
            "mouth_width": -0.2,
        },
    },
    "bynnex_bot": {
        "charging": {
            "eye_open": -0.85,
            "blush": 0.7,
            "body_rotation": 4.0,
            "antenna_rotation": -8.0,
            "mouth_width": 0.2,
        },
        "alarm": {
            "eye_open": 0.4,
            "mouth_open": 0.5,
            "antenna_rotation": 20.0,
            "body_rotation": -3.0,
            "brow_angle": 0.6,
        },
    },
}


def character_expressions(
    character: str | None = None,
) -> Mapping[str, Mapping[str, float]]:
    """Expression offsets exclusive to a character (empty for unknown ids)."""
    return CHARACTER_EXPRESSIONS.get(character or "", {})


def expression_names(character: str | None = None) -> tuple[str, ...]:
    """Shared expressions plus the character's own, sorted."""
    return tuple(sorted(set(EXPRESSIONS) | set(character_expressions(character))))


def _offsets(name: str, character: str | None) -> Mapping[str, float]:
    specific = character_expressions(character)
    if name in specific:
        return specific[name]
    try:
        return EXPRESSIONS[name]
    except KeyError as exc:
        choices = ", ".join(expression_names(character))
        raise AnimationError(f"expression must be one of {choices}") from exc


def apply_expression(
    pose: Pose,
    name: str,
    weight: float = 1.0,
    *,
    character: str | None = None,
) -> Pose:
    offsets = _offsets(name, character)
    if not 0.0 <= weight <= 1.0:
        raise AnimationError("expression weight must be between 0 and 1")
    if not offsets:
        return pose
    return pose.adjusted(offsets, weight)


def mouth_state(openness: float) -> str:
    """Map a 0..1 mouth opening to a stable named state."""
    if openness <= 0.08:
        return "closed"
    if openness <= 0.33:
        return "slightly_open"
    if openness <= 0.66:
        return "half_open"
    return "open"
