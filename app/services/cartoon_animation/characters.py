"""Character definitions. Tiko is the reference articulated character.

A character is only a palette plus a component tree; adding a new character
means declaring parts here (or in user code) and reusing the same renderer,
expressions and animation presets.

The BYNEX studio cast adds a chibi human presenter and a robot mascot. Both use
the same channels, layers and joints as Tiko, so no second engine is needed.
"""

from __future__ import annotations

from dataclasses import dataclass

from app.services.cartoon_animation.expressions import expression_names
from app.services.cartoon_animation.models import (
    AnimationError,
    Character,
    Part,
    Shape,
)

TIKO_PALETTE: dict[str, str] = {
    "ink": "#1D2B3A",
    "blue": "#4A90D9",
    "blue_dark": "#2F6FA8",
    "blue_light": "#AEDCF7",
    "yellow": "#FFD24A",
    "white": "#FFFFFF",
    "mouth": "#5B2333",
    "pink": "#F49AC1",
}


def _tiko_parts() -> tuple[Part, ...]:
    parts: list[Part] = []

    # Legs and feet sit behind the body.
    for side, x, rotation in (
        ("left", -44.0, "left_leg_rotation"),
        ("right", 44.0, "right_leg_rotation"),
    ):
        parts.append(
            Part(
                name=f"{side}_leg",
                shape=Shape(
                    "capsule", 30, 92, "blue_dark", "ink", 3, offset=(0, 46)
                ),
                parent=None,
                anchor=(x, 34),
                layer=10,
                rotation_channel=rotation,
            )
        )
        parts.append(
            Part(
                name=f"{side}_foot",
                shape=Shape("ellipse", 48, 24, "blue_dark", "ink", 3, offset=(0, 10)),
                parent=f"{side}_leg",
                anchor=(0, 92),
                layer=11,
            )
        )

    parts.append(
        Part(
            name="body",
            shape=Shape(
                "rounded_rect", 176, 196, "blue", "ink", 4, radius=58, offset=(0, -45)
            ),
            parent=None,
            anchor=(0, 0),
            layer=20,
            rotation_channel="body_rotation",
        )
    )
    # A lighter chest plate keeps the silhouette readable at 720x1280.
    parts.append(
        Part(
            name="chest",
            shape=Shape(
                "rounded_rect", 104, 92, "blue_light", "", 0, radius=34, offset=(0, -48)
            ),
            parent="body",
            anchor=(0, 0),
            layer=21,
        )
    )

    for side, x, rotation in (
        ("left", -84.0, "left_arm_rotation"),
        ("right", 84.0, "right_arm_rotation"),
    ):
        parts.append(
            Part(
                name=f"{side}_arm",
                shape=Shape(
                    "capsule", 26, 108, "blue_dark", "ink", 3, offset=(0, 50)
                ),
                parent="body",
                anchor=(x, -112),
                layer=25,
                rotation_channel=rotation,
            )
        )
        parts.append(
            Part(
                name=f"{side}_hand",
                shape=Shape("ellipse", 38, 38, "blue_light", "ink", 3),
                parent=f"{side}_arm",
                anchor=(0, 106),
                layer=26,
            )
        )

    parts.append(
        Part(
            name="head",
            shape=Shape(
                "rounded_rect", 200, 172, "blue_light", "ink", 4, radius=54, offset=(0, -80)
            ),
            parent="body",
            anchor=(0, -146),
            layer=40,
            rotation_channel="head_rotation",
            translation_channels=("head_x", "head_y"),
        )
    )
    # Visor strip behind the eyes.
    parts.append(
        Part(
            name="visor",
            shape=Shape(
                "rounded_rect", 156, 82, "white", "ink", 3, radius=36, offset=(0, -98)
            ),
            parent="head",
            anchor=(0, 0),
            layer=41,
        )
    )

    for side, x in (("left", -42.0), ("right", 42.0)):
        parts.append(
            Part(
                name=f"{side}_eye",
                shape=Shape("ellipse", 56, 64, "white", "ink", 3),
                parent="head",
                anchor=(x, -100),
                layer=44,
                dynamic="eye",
            )
        )
        parts.append(
            Part(
                name=f"{side}_pupil",
                shape=Shape("ellipse", 24, 28, "ink"),
                parent=f"{side}_eye",
                anchor=(0, 0),
                layer=46,
                dynamic="pupil",
            )
        )
        parts.append(
            Part(
                name=f"{side}_brow",
                shape=Shape("rounded_rect", 38, 9, "ink", "", 0, radius=4),
                parent="head",
                anchor=(x, -142),
                layer=47,
                dynamic="brow",
            )
        )
        parts.append(
            Part(
                name=f"{side}_blush",
                shape=Shape("ellipse", 32, 16, "pink"),
                parent="head",
                anchor=(x * 1.65, -60),
                layer=43,
                dynamic="blush",
            )
        )

    parts.append(
        Part(
            name="mouth",
            shape=Shape(
                "rounded_rect", 54, 44, "mouth", "ink", 2, radius=18
            ),
            parent="head",
            anchor=(0, -44),
            layer=45,
            dynamic="mouth",
        )
    )

    parts.append(
        Part(
            name="antenna",
            shape=Shape("capsule", 12, 58, "yellow", "ink", 2, offset=(0, -29)),
            parent="head",
            anchor=(0, -162),
            layer=48,
            rotation_channel="antenna_rotation",
        )
    )
    parts.append(
        Part(
            name="antenna_ball",
            shape=Shape("ellipse", 30, 30, "yellow", "ink", 3),
            parent="antenna",
            anchor=(0, -58),
            layer=49,
        )
    )
    return tuple(parts)


def tiko(palette: dict[str, str] | None = None) -> Character:
    colors = dict(TIKO_PALETTE)
    if palette:
        unknown = set(palette) - set(colors)
        if unknown:
            raise AnimationError(
                f"unknown Tiko palette keys: {', '.join(sorted(unknown))}"
            )
        colors.update(palette)
    return Character(
        id="tiko",
        name="Tiko",
        palette=colors,
        parts=_tiko_parts(),
        canvas=(480.0, 660.0),
        origin=(240.0, 500.0),
    )


BYNNEX_PRESENTER_PALETTE: dict[str, str] = {
    "ink": "#1D2B3A",
    "skin": "#F6C9A4",
    "skin_shade": "#E0A87F",
    "hair": "#2A1F1A",
    "shirt": "#2D7DD2",
    "shirt_dark": "#1F5A9C",
    "pants": "#33415C",
    "shoe": "#1D2B3A",
    "white": "#FFFFFF",
    "mouth": "#5B2333",
    "pink": "#F49AC1",
}


def _bynnex_presenter_parts() -> tuple[Part, ...]:
    """Chibi human presenter: big head, short body, same joint anchors as Tiko."""
    parts: list[Part] = []

    for side, x, rotation in (
        ("left", -44.0, "left_leg_rotation"),
        ("right", 44.0, "right_leg_rotation"),
    ):
        parts.append(
            Part(
                name=f"{side}_leg",
                shape=Shape("capsule", 32, 88, "pants", "ink", 3, offset=(0, 44)),
                parent=None,
                anchor=(x, 34),
                layer=10,
                rotation_channel=rotation,
            )
        )
        parts.append(
            Part(
                name=f"{side}_shoe",
                shape=Shape("ellipse", 54, 26, "shoe", "ink", 3, offset=(0, 10)),
                parent=f"{side}_leg",
                anchor=(0, 88),
                layer=11,
            )
        )

    parts.append(
        Part(
            name="body",
            shape=Shape(
                "rounded_rect", 176, 196, "shirt", "ink", 4, radius=52, offset=(0, -45)
            ),
            parent=None,
            anchor=(0, 0),
            layer=20,
            rotation_channel="body_rotation",
        )
    )
    # Waistband and chest badge keep the silhouette readable at 720x1280.
    parts.append(
        Part(
            name="waistband",
            shape=Shape(
                "rounded_rect", 168, 34, "pants", "", 0, radius=14, offset=(0, 40)
            ),
            parent="body",
            anchor=(0, 0),
            layer=21,
        )
    )
    parts.append(
        Part(
            name="badge",
            shape=Shape(
                "rounded_rect", 54, 54, "white", "ink", 3, radius=16, offset=(0, -60)
            ),
            parent="body",
            anchor=(0, 0),
            layer=22,
        )
    )
    parts.append(
        Part(
            name="neck",
            shape=Shape(
                "rounded_rect", 52, 40, "skin_shade", "", 0, radius=12, offset=(0, -10)
            ),
            parent="body",
            anchor=(0, -146),
            layer=35,
        )
    )

    for side, x, rotation in (
        ("left", -84.0, "left_arm_rotation"),
        ("right", 84.0, "right_arm_rotation"),
    ):
        parts.append(
            Part(
                name=f"{side}_sleeve",
                shape=Shape("capsule", 32, 58, "shirt_dark", "ink", 3, offset=(0, 29)),
                parent="body",
                anchor=(x, -112),
                layer=25,
                rotation_channel=rotation,
            )
        )
        parts.append(
            Part(
                name=f"{side}_forearm",
                shape=Shape("capsule", 24, 58, "skin", "ink", 3, offset=(0, 29)),
                parent=f"{side}_sleeve",
                anchor=(0, 56),
                layer=26,
            )
        )
        parts.append(
            Part(
                name=f"{side}_hand",
                shape=Shape("ellipse", 34, 34, "skin", "ink", 3),
                parent=f"{side}_forearm",
                anchor=(0, 56),
                layer=27,
            )
        )

    parts.append(
        Part(
            name="head",
            shape=Shape("ellipse", 210, 196, "skin", "ink", 4, offset=(0, -70)),
            parent="body",
            anchor=(0, -146),
            layer=40,
            rotation_channel="head_rotation",
            translation_channels=("head_x", "head_y"),
        )
    )
    for side, x in (("left", -104.0), ("right", 104.0)):
        parts.append(
            Part(
                name=f"{side}_ear",
                shape=Shape("ellipse", 38, 50, "skin_shade", "ink", 3),
                parent="head",
                anchor=(x, -74),
                layer=39,
            )
        )
    # Hair cap and side locks sit above the face but below nothing else.
    parts.append(
        Part(
            name="hair",
            shape=Shape(
                "rounded_rect", 226, 100, "hair", "ink", 3, radius=50, offset=(0, -170)
            ),
            parent="head",
            anchor=(0, 0),
            layer=43,
        )
    )
    for side, x in (("left", -100.0), ("right", 100.0)):
        parts.append(
            Part(
                name=f"{side}_lock",
                shape=Shape(
                    "rounded_rect", 26, 92, "hair", "ink", 3, radius=13, offset=(0, -70)
                ),
                parent="head",
                anchor=(x, -60),
                layer=43,
            )
        )

    for side, x in (("left", -44.0), ("right", 44.0)):
        parts.append(
            Part(
                name=f"{side}_eye",
                shape=Shape("ellipse", 54, 62, "white", "ink", 3),
                parent="head",
                anchor=(x, -72),
                layer=44,
                dynamic="eye",
            )
        )
        parts.append(
            Part(
                name=f"{side}_pupil",
                shape=Shape("ellipse", 24, 28, "ink"),
                parent=f"{side}_eye",
                anchor=(0, 0),
                layer=46,
                dynamic="pupil",
            )
        )
        parts.append(
            Part(
                name=f"{side}_brow",
                shape=Shape("rounded_rect", 34, 8, "hair", "", 0, radius=4),
                parent="head",
                anchor=(x, -106),
                layer=47,
                dynamic="brow",
            )
        )
        parts.append(
            Part(
                name=f"{side}_blush",
                shape=Shape("ellipse", 30, 15, "pink"),
                parent="head",
                anchor=(x * 1.6, -36),
                layer=43,
                dynamic="blush",
            )
        )

    parts.append(
        Part(
            name="mouth",
            shape=Shape("rounded_rect", 46, 38, "mouth", "ink", 2, radius=16),
            parent="head",
            anchor=(0, -26),
            layer=45,
            dynamic="mouth",
        )
    )
    return tuple(parts)


def bynnex_presenter(palette: dict[str, str] | None = None) -> Character:
    colors = dict(BYNNEX_PRESENTER_PALETTE)
    if palette:
        unknown = set(palette) - set(colors)
        if unknown:
            raise AnimationError(
                "unknown BYNEX presenter palette keys: "
                + ", ".join(sorted(unknown))
            )
        colors.update(palette)
    return Character(
        id="bynnex_presenter",
        name="Nexa",
        palette=colors,
        parts=_bynnex_presenter_parts(),
        canvas=(480.0, 660.0),
        origin=(240.0, 500.0),
    )


BYNNEX_BOT_PALETTE: dict[str, str] = {
    "ink": "#14233A",
    "shell": "#E9EEF5",
    "shell_dark": "#B9C6D8",
    "screen": "#101C2E",
    "glow": "#37E0C8",
    "glow_soft": "#9BF3E7",
    "accent": "#FF7A45",
    "pink": "#FF8FB1",
}


def _bynnex_bot_parts() -> tuple[Part, ...]:
    """Hovering robot mascot: a screen face, a jet and no legs."""
    parts: list[Part] = [
        Part(
            name="jet",
            shape=Shape("ellipse", 34, 46, "glow", "", 0, offset=(0, 18)),
            parent=None,
            anchor=(0, 44),
            layer=6,
        ),
        Part(
            name="body",
            shape=Shape(
                "rounded_rect", 168, 132, "shell", "ink", 4, radius=44, offset=(0, -16)
            ),
            parent=None,
            anchor=(0, 0),
            layer=20,
            rotation_channel="body_rotation",
        ),
        Part(
            name="vent",
            shape=Shape(
                "rounded_rect", 92, 16, "accent", "", 0, radius=8, offset=(0, 22)
            ),
            parent="body",
            anchor=(0, 0),
            layer=21,
        ),
        Part(
            name="neck",
            shape=Shape(
                "capsule", 44, 34, "shell_dark", "", 0, offset=(0, -10)
            ),
            parent="body",
            anchor=(0, -88),
            layer=35,
        ),
    ]

    for side, x, rotation in (
        ("left", -88.0, "left_arm_rotation"),
        ("right", 88.0, "right_arm_rotation"),
    ):
        parts.append(
            Part(
                name=f"{side}_arm",
                shape=Shape("capsule", 24, 86, "shell_dark", "ink", 3, offset=(0, 40)),
                parent="body",
                anchor=(x, -40),
                layer=25,
                rotation_channel=rotation,
            )
        )
        parts.append(
            Part(
                name=f"{side}_hand",
                shape=Shape("ellipse", 34, 34, "accent", "ink", 3),
                parent=f"{side}_arm",
                anchor=(0, 84),
                layer=26,
            )
        )

    parts.append(
        Part(
            name="head",
            shape=Shape(
                "rounded_rect", 206, 176, "shell", "ink", 4, radius=56, offset=(0, -78)
            ),
            parent="body",
            anchor=(0, -100),
            layer=40,
            rotation_channel="head_rotation",
            translation_channels=("head_x", "head_y"),
        )
    )
    for side, x in (("left", -104.0), ("right", 104.0)):
        parts.append(
            Part(
                name=f"{side}_bolt",
                shape=Shape("ellipse", 38, 38, "shell_dark", "ink", 3),
                parent="head",
                anchor=(x, -78),
                layer=39,
            )
        )
    parts.append(
        Part(
            name="screen",
            shape=Shape(
                "rounded_rect", 162, 118, "screen", "ink", 3, radius=30, offset=(0, -78)
            ),
            parent="head",
            anchor=(0, 0),
            layer=41,
        )
    )

    for side, x in (("left", -40.0), ("right", 40.0)):
        parts.append(
            Part(
                name=f"{side}_eye",
                shape=Shape("ellipse", 52, 56, "glow"),
                parent="head",
                anchor=(x, -88),
                layer=44,
                dynamic="eye",
            )
        )
        parts.append(
            Part(
                name=f"{side}_pupil",
                shape=Shape("ellipse", 22, 24, "screen"),
                parent=f"{side}_eye",
                anchor=(0, 0),
                layer=46,
                dynamic="pupil",
            )
        )
        parts.append(
            Part(
                name=f"{side}_brow",
                shape=Shape("rounded_rect", 36, 8, "glow", "", 0, radius=4),
                parent="head",
                anchor=(x, -134),
                layer=47,
                dynamic="brow",
            )
        )
        parts.append(
            Part(
                name=f"{side}_blush",
                shape=Shape("ellipse", 28, 13, "pink"),
                parent="head",
                anchor=(x * 1.7, -38),
                layer=43,
                dynamic="blush",
            )
        )

    parts.append(
        Part(
            name="mouth",
            shape=Shape("rounded_rect", 46, 32, "glow", "", 0, radius=14),
            parent="head",
            anchor=(0, -30),
            layer=45,
            dynamic="mouth",
        )
    )
    parts.append(
        Part(
            name="antenna",
            shape=Shape("capsule", 10, 44, "accent", "ink", 2, offset=(0, -22)),
            parent="head",
            anchor=(0, -150),
            layer=48,
            rotation_channel="antenna_rotation",
        )
    )
    parts.append(
        Part(
            name="antenna_ball",
            shape=Shape("ellipse", 26, 26, "glow", "ink", 3),
            parent="antenna",
            anchor=(0, -42),
            layer=49,
        )
    )
    return tuple(parts)


def bynnex_bot(palette: dict[str, str] | None = None) -> Character:
    colors = dict(BYNNEX_BOT_PALETTE)
    if palette:
        unknown = set(palette) - set(colors)
        if unknown:
            raise AnimationError(
                f"unknown BYNEX bot palette keys: {', '.join(sorted(unknown))}"
            )
        colors.update(palette)
    return Character(
        id="bynnex_bot",
        name="Byto",
        palette=colors,
        parts=_bynnex_bot_parts(),
        canvas=(480.0, 660.0),
        origin=(240.0, 500.0),
    )


CHARACTER_PRESETS = {
    "tiko": tiko,
    "bynnex_presenter": bynnex_presenter,
    "bynnex_bot": bynnex_bot,
}


@dataclass(frozen=True)
class CharacterSheet:
    """Editorial sheet for the studio cast: who the character is and what it can do.

    ``expressions`` is the resolved expression set (shared plus the character's
    own accents from ``expressions.CHARACTER_EXPRESSIONS``) and
    ``animations`` lists the presets the character was designed for. Every
    preset still works on every character: the list is guidance, not a lock.
    """

    id: str
    role: str
    description: str
    expressions: tuple[str, ...]
    animations: tuple[str, ...]

    def document(self) -> dict:
        character = get_character(self.id)
        return {
            "id": self.id,
            "name": character.name,
            "role": self.role,
            "description": self.description,
            "expressions": list(self.expressions),
            "animations": list(self.animations),
        }


CHARACTER_SHEETS: dict[str, CharacterSheet] = {
    "tiko": CharacterSheet(
        id="tiko",
        role="reference",
        description="blue articulated robot used as the reference character",
        expressions=expression_names("tiko"),
        animations=(
            "idle",
            "blink",
            "look_left",
            "look_right",
            "talk",
            "wave",
            "walk",
            "jump",
            "happy",
            "surprised",
            "head_tilt",
            "pick_up",
            "point",
            "water_plant",
            "celebrate",
        ),
    ),
    "bynnex_presenter": CharacterSheet(
        id="bynnex_presenter",
        role="presenter",
        description="chibi human host in a blue studio shirt with a white badge",
        expressions=expression_names("bynnex_presenter"),
        animations=(
            "idle",
            "blink",
            "look_left",
            "look_right",
            "talk",
            "wave",
            "walk",
            "happy",
            "surprised",
            "head_tilt",
            "point",
            "celebrate",
        ),
    ),
    "bynnex_bot": CharacterSheet(
        id="bynnex_bot",
        role="mascot",
        description="hovering robot mascot with a teal screen face and antenna",
        expressions=expression_names("bynnex_bot"),
        animations=(
            "idle",
            "blink",
            "look_left",
            "look_right",
            "talk",
            "wave",
            "jump",
            "happy",
            "surprised",
            "head_tilt",
            "celebrate",
        ),
    ),
}


def character_names() -> tuple[str, ...]:
    return tuple(sorted(CHARACTER_PRESETS))


def get_character_sheet(name: str = "tiko") -> CharacterSheet:
    try:
        return CHARACTER_SHEETS[name]
    except KeyError as exc:
        choices = ", ".join(character_names())
        raise AnimationError(f"character sheet must be one of {choices}") from exc


def get_character(name: str = "tiko", palette: dict[str, str] | None = None) -> Character:
    try:
        factory = CHARACTER_PRESETS[name]
    except KeyError as exc:
        choices = ", ".join(character_names())
        raise AnimationError(f"character preset must be one of {choices}") from exc
    return factory(palette)
