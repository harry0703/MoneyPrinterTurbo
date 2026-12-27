"""Regression coverage for extracted WebUI infrastructure."""

from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from webui.core import settings, widgets


def test_config_helpers_resolve_current_section_and_never_block(monkeypatch):
    cfg = SimpleNamespace(**{
        name: {} for name in (
            "app", "azure", "chatterbox", "kokoro", "elevenlabs",
            "minimax_tts", "siliconflow", "fish_audio", "voxcpm", "aniwaffle", "ui",
        )
    })
    cfg.update_config_nonblocking = Mock(return_value=False)
    cfg.delete_config_nonblocking = Mock(return_value=True)
    cfg.try_save_config = Mock(return_value=False)
    monkeypatch.setattr(settings, "config", cfg)
    original = cfg.ui
    cfg.ui = {"language": "en"}
    assert settings.runtime_config_sections()["ui"] is cfg.ui
    assert settings.runtime_config_sections()["ui"] is not original
    assert settings._set_runtime_config("ui", "font_size", 60) is False
    cfg.update_config_nonblocking.assert_called_once_with(cfg.ui, "font_size", 60)
    assert settings._delete_runtime_config("ui", "font_size") is True
    cfg.delete_config_nonblocking.assert_called_once_with(cfg.ui, "font_size")
    assert settings._save_runtime_config() is False
    cfg.try_save_config.assert_called_once_with()


@pytest.mark.parametrize("value,expected", [(True, 60), ("nan", 60), ("inf", 60), (200, 100), (10, 30), ("72", 72)])
def test_saved_number_validation(monkeypatch, value, expected):
    monkeypatch.setattr(settings, "config", SimpleNamespace(ui={"size": value}))
    assert settings._saved_ui_number("size", 60, 30, 100) == expected


def test_stable_widget_key_and_value_survive_rerun(monkeypatch):
    state = {"ui_language": "zh"}
    select = Mock(side_effect=lambda label, **kwargs: state[kwargs["key"]])
    segment = Mock(side_effect=lambda label, **kwargs: state[kwargs["key"]])
    monkeypatch.setattr(widgets, "st", SimpleNamespace(
        session_state=state, selectbox=select, segmented_control=segment,
    ))
    monkeypatch.setattr(widgets, "config", SimpleNamespace(ui={"language": "en"}))
    assert widgets.localized_widget_key("font", "tts") == "font_zh_tts"
    assert widgets.stable_selectbox("Font", ["a", "b"], "a", "font") == "a"
    widgets._set_stable_widget_value("font", "b")
    assert widgets.stable_selectbox("Font", ["b", "a"], "a", "font") == "b"
    assert widgets.stable_selectbox("Font", ["a"], "a", "font") == "a"
    assert widgets.stable_segmented_control("Mode", ["x", "y"], "y", "mode") == "y"
    state["ui_language"] = "en"
    assert widgets.localized_widget_key("font") == "font_en"
    assert widgets.stable_selectbox("Font", ["a", "b"], "b", "font") == "b"
    assert state["font_zh"] == "a"
    with pytest.raises(ValueError):
        widgets.stable_selectbox("Font", [], "a", "font")
