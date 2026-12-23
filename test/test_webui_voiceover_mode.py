"""Voiceover mode fallback behavior for real Streamlit controls."""

import pytest
from streamlit.testing.v1 import AppTest

from app.services import voice
from webui.features.audio import voiceover_panel


def _show_voice_mode(saved_mode, tts_server):
    from webui.features.audio.voiceover_panel import render_voice_mode

    render_voice_mode(saved_mode, saved_tts_server=tts_server, tr=str)


@pytest.mark.parametrize(
    ("saved_mode", "tts_server", "expected"),
    [
        (None, voice.NO_VOICE_NAME, "none"),
        (None, "azure-tts-v1", "tts"),
        ("upload", voice.NO_VOICE_NAME, "upload"),
        ("obsolete", "azure-tts-v1", "tts"),
        (["upload"], voice.NO_VOICE_NAME, "none"),
        ({"mode": "upload"}, "azure-tts-v1", "tts"),
    ],
)
def test_voice_mode_conservatively_falls_back_to_legacy_setting(
    monkeypatch, saved_mode, tts_server, expected
):
    writes = []
    monkeypatch.setattr(
        voiceover_panel, "_set_runtime_config", lambda *args: writes.append(args)
    )
    app = AppTest.from_function(_show_voice_mode, args=(saved_mode, tts_server)).run()
    assert not app.exception
    assert app.segmented_control[0].value == expected
    assert writes == [("ui", "voice_mode", expected)]
