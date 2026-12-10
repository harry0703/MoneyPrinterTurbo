# -*- coding: utf-8 -*-
"""Character library panel: expression choices must follow the selected preset.

The panel is driven by ``expression_names(preset)``. These tests render the real
``_render_characters`` helper through Streamlit's AppTest and check that the
expression selector, the preview call and preset switches stay consistent.
"""

import tempfile
import unittest
from pathlib import Path

from streamlit.testing.v1 import AppTest

from app.services.cartoon_animation import CHARACTER_PRESETS, expression_names

_ROOT = Path(__file__).resolve().parents[2]

_SCRIPT = """
from pathlib import Path

import streamlit as st
from PIL import Image

from app.services.cartoon_studio_workspace import StudioStore
from webui.cartoon_studio import _render_characters


class PreviewStore(StudioStore):
    def render_character_preview(self, preset="tiko", expression="neutral"):
        calls = list(st.session_state.get("preview_calls", []))
        calls.append((preset, expression))
        st.session_state["preview_calls"] = calls
        target = Path(st.session_state["preview_dir"]) / f"{preset}-{expression}.png"
        if not target.is_file():
            Image.new("RGBA", (16, 24), (0, 0, 0, 0)).save(target)
        return str(target)


_render_characters(PreviewStore())
"""


class TestCharacterPanel(unittest.TestCase):
    def setUp(self):
        self._directory = tempfile.TemporaryDirectory()
        self.addCleanup(self._directory.cleanup)
        self.app = AppTest.from_string(_SCRIPT, default_timeout=30)
        self.app.session_state["preview_dir"] = self._directory.name
        self.app.run()
        self.assertFalse(self.app.exception)

    def _select_preset(self, preset: str):
        self.app.selectbox(key="cartoon_char_preset").select(preset).run()
        self.assertFalse(self.app.exception)
        return self.app.selectbox(key="cartoon_char_expression")

    def test_preset_selector_lists_every_engine_preset(self):
        self.assertEqual(
            self.app.selectbox(key="cartoon_char_preset").options,
            sorted(CHARACTER_PRESETS),
        )

    def test_expression_options_follow_the_selected_preset(self):
        for preset in sorted(CHARACTER_PRESETS):
            with self.subTest(preset=preset):
                expression = self._select_preset(preset)
                self.assertEqual(expression.options, list(expression_names(preset)))

    def test_preset_specific_expression_is_used_for_the_preview(self):
        expression = self._select_preset("bynnex_presenter")
        self.assertIn("thinking", expression.options)
        expression.select("thinking").run()
        self.assertFalse(self.app.exception)

        self.app.button(key="cartoon_char_preview").click().run()
        self.assertFalse(self.app.exception)
        self.assertEqual(
            self.app.session_state["preview_calls"], [("bynnex_presenter", "thinking")]
        )

    def test_switching_preset_drops_the_previous_expression(self):
        expression = self._select_preset("bynnex_presenter")
        expression.select("explaining").run()
        self.assertFalse(self.app.exception)

        expression = self._select_preset("tiko")
        self.assertFalse(self.app.exception)
        self.assertEqual(expression.options, list(expression_names("tiko")))
        self.assertIn(expression.value, expression.options)
        self.assertNotIn("explaining", expression.options)

    def test_bot_offers_its_own_expressions(self):
        expression = self._select_preset("bynnex_bot")
        for name in ("charging", "alarm"):
            self.assertIn(name, expression.options)
        expression.select("charging").run()
        self.assertFalse(self.app.exception)
        self.app.button(key="cartoon_char_preview").click().run()
        self.assertFalse(self.app.exception)
        self.assertEqual(
            self.app.session_state["preview_calls"], [("bynnex_bot", "charging")]
        )


if __name__ == "__main__":
    unittest.main()
