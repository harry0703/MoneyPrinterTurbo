# -*- coding: utf-8 -*-
import tempfile
import unittest
from pathlib import Path

from PIL import ImageChops

from app.services.cartoon_animation import (
    CHARACTER_PRESETS,
    AnimationError,
    Pose,
    animation_names,
    apply_expression,
    bynnex_bot,
    bynnex_presenter,
    character_names,
    expression_names,
    get_character,
    get_character_sheet,
    render_character,
)
from app.services.cartoon_animation.validation import (
    parse_project_animation,
    parse_scene_animation,
)
from app.services.cartoon_studio_workspace import StudioStore

_SHARED_EXPRESSIONS = {
    "neutral",
    "happy",
    "surprised",
    "curious",
    "sad",
    "determined",
}
_CAST = {"tiko", "bynnex_presenter", "bynnex_bot"}


class TestStudioCast(unittest.TestCase):
    def test_character_names_match_the_registry(self):
        self.assertEqual(set(character_names()), _CAST)
        self.assertEqual(set(CHARACTER_PRESETS), _CAST)

    def test_every_preset_renders_deterministically(self):
        for name in character_names():
            with self.subTest(character=name):
                character = get_character(name)
                first = render_character(character, Pose())
                second = render_character(character, Pose())
                self.assertEqual(first.size, (480, 660))
                self.assertEqual(first.mode, "RGBA")
                self.assertEqual(first.tobytes(), second.tobytes())
                self.assertIsNotNone(first.getbbox())
                self.assertGreater(first.getchannel("A").getextrema()[1], 0)

    def test_cast_shares_the_reference_canvas_and_origin(self):
        reference = get_character("tiko")
        for name in character_names():
            with self.subTest(character=name):
                character = get_character(name)
                self.assertEqual(character.canvas, reference.canvas)
                self.assertEqual(character.origin, reference.origin)

    def test_sheets_match_the_engine(self):
        supported = set(animation_names())
        for name in character_names():
            with self.subTest(character=name):
                sheet = get_character_sheet(name)
                character = get_character(name)
                self.assertEqual(sheet.id, name)
                self.assertEqual(sheet.expressions, expression_names(name))
                self.assertTrue(sheet.role)
                self.assertTrue(sheet.description)
                self.assertLessEqual(set(sheet.animations), supported)
                self.assertIn("idle", sheet.animations)
                document = sheet.document()
                self.assertEqual(document["name"], character.name)
                self.assertEqual(document["expressions"], list(sheet.expressions))

    def test_unknown_palette_key_fails_instead_of_painting(self):
        with self.assertRaisesRegex(AnimationError, "unknown BYNEX bot palette"):
            bynnex_bot({"sparkle": "#ffffff"})
        with self.assertRaisesRegex(
            AnimationError, "unknown BYNEX presenter palette"
        ):
            bynnex_presenter({"sparkle": "#ffffff"})

    def test_palette_override_keeps_the_character_identity(self):
        character = bynnex_presenter({"shirt": "#FF0000"})
        self.assertEqual(character.id, "bynnex_presenter")
        self.assertEqual(character.palette["shirt"], "#FF0000")
        # The base palette is copied, never mutated.
        self.assertNotEqual(
            get_character("bynnex_presenter").palette["shirt"], "#FF0000"
        )


class TestCharacterExpressions(unittest.TestCase):
    def test_every_character_keeps_the_shared_set(self):
        for name in character_names():
            with self.subTest(character=name):
                self.assertLessEqual(
                    _SHARED_EXPRESSIONS, set(expression_names(name))
                )

    def test_accents_are_exclusive_to_their_character(self):
        self.assertIn("excited", expression_names("bynnex_presenter"))
        self.assertIn("explaining", expression_names("bynnex_presenter"))
        self.assertIn("thinking", expression_names("bynnex_presenter"))
        self.assertIn("charging", expression_names("bynnex_bot"))
        self.assertIn("alarm", expression_names("bynnex_bot"))
        for accent in ("excited", "explaining", "thinking", "charging", "alarm"):
            self.assertNotIn(accent, expression_names("tiko"))
        self.assertNotIn("explaining", expression_names("bynnex_bot"))
        self.assertNotIn("alarm", expression_names("bynnex_presenter"))
        # Without a character only the shared set is advertised.
        self.assertEqual(set(expression_names()), _SHARED_EXPRESSIONS)

    def test_character_accents_move_the_expected_channels(self):
        base = Pose()
        explaining = apply_expression(
            base, "explaining", character="bynnex_presenter"
        )
        self.assertLess(explaining.value("right_arm_rotation"), -30.0)
        self.assertNotEqual(explaining.value("head_rotation"), 0.0)

        charging = apply_expression(base, "charging", character="bynnex_bot")
        self.assertLess(charging.value("eye_open"), 0.5)
        self.assertGreater(charging.value("blush"), 0.5)

    def test_zero_weight_keeps_the_pose_unchanged(self):
        base = Pose()
        accented = apply_expression(
            base, "excited", 0.0, character="bynnex_presenter"
        )
        self.assertEqual(accented.as_dict(), base.as_dict())

    def test_unknown_expression_lists_the_characters_choices(self):
        with self.assertRaisesRegex(
            AnimationError, "expression must be one of"
        ) as context:
            apply_expression(Pose(), "excited", character="bynnex_bot")
        self.assertIn("alarm", str(context.exception))
        self.assertNotIn("excited", str(context.exception))

    def test_shared_expression_still_works_with_a_character(self):
        happy = apply_expression(Pose(), "happy", character="bynnex_presenter")
        self.assertGreater(happy.value("blush"), 0.0)
        self.assertGreater(happy.value("mouth_open"), 0.0)


class TestManifestExpressions(unittest.TestCase):
    def _project(self):
        return parse_project_animation(
            {
                "characters": [
                    {"id": "nexa", "preset": "bynnex_presenter"},
                    {"id": "byto", "preset": "bynnex_bot"},
                ]
            }
        )

    def test_scene_accepts_the_cast_characters_own_expression(self):
        scene = parse_scene_animation(
            {"character": "nexa", "expression": "explaining"}, self._project()
        )
        self.assertEqual(scene.expression, "explaining")

    def test_scene_rejects_another_characters_expression(self):
        with self.assertRaisesRegex(
            AnimationError, "expression must be one of"
        ) as context:
            parse_scene_animation(
                {"character": "byto", "expression": "explaining"}, self._project()
            )
        self.assertIn("alarm", str(context.exception))
        self.assertNotIn("explaining", str(context.exception))

    def test_scene_rejects_mascot_accent_on_the_presenter(self):
        with self.assertRaises(AnimationError):
            parse_scene_animation(
                {"character": "nexa", "expression": "alarm"}, self._project()
            )

    def test_scene_without_a_character_keeps_the_shared_set(self):
        project = self._project()
        self.assertEqual(
            parse_scene_animation({"expression": "happy"}, project).expression,
            "happy",
        )
        with self.assertRaises(AnimationError):
            parse_scene_animation({"expression": "charging"}, project)


class TestWorkspaceCastLibrary(unittest.TestCase):
    def test_library_reports_sheets_and_previews_own_expressions(self):
        with tempfile.TemporaryDirectory() as temporary:
            store = StudioStore(Path(temporary))
            entries = {item["id"]: item for item in store.characters()}
            self.assertEqual(set(entries), _CAST)
            presenter = entries["bynnex_presenter"]
            self.assertEqual(presenter["role"], "presenter")
            self.assertIn("excited", presenter["expressions"])
            self.assertIn("charging", entries["bynnex_bot"]["expressions"])
            self.assertNotIn("charging", entries["tiko"]["expressions"])
            preview = store.render_character_preview(
                "bynnex_presenter", "explaining"
            )
            self.assertTrue(Path(preview).is_file())
            self.assertIsNotNone(
                ImageChops.difference(
                    render_character(
                        get_character("bynnex_presenter"), Pose()
                    ).convert("RGB"),
                    render_character(
                        get_character("bynnex_presenter"),
                        apply_expression(
                            Pose(), "explaining", character="bynnex_presenter"
                        ),
                    ).convert("RGB"),
                ).getbbox()
            )


if __name__ == "__main__":
    unittest.main()
