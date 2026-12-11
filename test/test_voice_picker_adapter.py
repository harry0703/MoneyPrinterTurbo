"""Presentation and fallback tests without external synthesis calls."""
from types import SimpleNamespace

import pytest

from webui.features.audio import voice_select as picker
from app.providers.tts.voices import VoiceOption


def test_grouped_data_keeps_full_model_identity_and_unknown_metadata():
    voices = [
        VoiceOption("siliconflow:Org/CosyVoice2:alex-Male", "alex", model="Org/CosyVoice2", gender="Male"),
        VoiceOption("siliconflow:Other/CosyVoice2:alex-Male", "alex", model="Other/CosyVoice2", gender="Male"),
        VoiceOption("siliconflow:Org/OtherModel:anna-Female", "anna", model="Org/OtherModel", gender="Female"),
        VoiceOption("future:id", "future:id"),
    ]
    result = picker._picker_data(voices, voices[0].value, "siliconflow", str)
    assert [item["value"] for item in result["options"]] == [item.value for item in voices]
    assert [item["groupLabel"] for item in result["options"]] == [
        "Org/CosyVoice2", "Other/CosyVoice2", "OtherModel", "",
    ]
    assert result["options"][-1]["gender"] == ""
    assert not result["allowCustom"]


def test_same_name_same_group_is_disambiguated_without_changing_identity():
    options = [
        VoiceOption("elevenlabs:id-1:Voice", "Voice"),
        VoiceOption("elevenlabs:id-2:Voice", "Voice"),
    ]
    data = picker._picker_data(options, options[0].value, "elevenlabs", str)
    assert [item["detail"] for item in data["options"]] == [item.value for item in options]


@pytest.mark.parametrize("value,expected", [
    ("  Custom:Male-name  ", "minimax:Custom:Male-name"),
    ("minimax:Custom:Male-name", "minimax:Custom:Male-name"),
    ("minimax: ", ""), ("", ""),
])
def test_minimax_custom_id_preserves_opaque_content(value, expected):
    assert picker._normalize_minimax_id(value) == expected


def test_missing_assets_fall_back_without_changing_selected_id(monkeypatch):
    monkeypatch.delenv("MPT_NATIVE_VOICE_SELECT", raising=False)
    state = {"speech_synthesis_select_edge": "b"}
    warnings = []
    monkeypatch.setattr(picker, "st", SimpleNamespace(
        session_state=state, warning=warnings.append, button=lambda *args, **kwargs: False,
    ))

    def unavailable(*args, **kwargs):
        raise FileNotFoundError("select.js")

    monkeypatch.setattr(picker, "voice_selectbox", unavailable)
    calls = []

    def native(label, options, default, **kwargs):
        calls.append((options, default))
        return default

    selected = picker.render_voice_select(
        [VoiceOption("a", "A"), VoiceOption("b", "B")], "edge", "a",
        script_language="", ui_language="en", translate=str,
        stable_selectbox=native, localized_key=str,
    )
    assert selected == "b"
    assert calls == [(["a", "b"], "b")]
    assert state["voice_picker_native"] is True
    assert warnings == ["Voice Picker Assets Unavailable"]


def test_enhanced_picker_uses_one_native_help_label(monkeypatch):
    from contextlib import nullcontext
    from unittest.mock import Mock
    from webui.components import voice_select as component_module

    markdown = Mock()
    render = Mock(return_value=SimpleNamespace(choice=None))
    declare = Mock(return_value=render)
    monkeypatch.setattr(component_module, "st", SimpleNamespace(
        markdown=markdown, container=lambda **kwargs: nullcontext(),
        components=SimpleNamespace(v2=SimpleNamespace(component=declare)),
    ))
    data = picker._picker_data([VoiceOption("a", "A")], "a", "edge", str)

    assert component_module.voice_selectbox(data, "voice") == ("a", False)
    markdown.assert_called_once_with("Voice Picker Label", help="Voice Picker Help", width="content")
    assert render.call_args.kwargs["key"] == "voice_component"
    assert render.call_args.kwargs["data"]["value"] == "a"

    # Missing assets must not leave a second visible label above the fallback.
    markdown.reset_mock()
    monkeypatch.setattr(component_module, "_read_assets", Mock(side_effect=FileNotFoundError("select.js")))
    with pytest.raises(FileNotFoundError):
        component_module.voice_selectbox(data, "voice")
    markdown.assert_not_called()
