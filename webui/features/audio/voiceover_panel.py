"""Voiceover mode and file-upload controls for the creation page."""

import streamlit as st

from app.services import voice
from webui.core.settings import _saved_ui_choice, _set_runtime_config
from webui.core.widgets import stable_segmented_control, stable_selectbox, upload_widget_key
from webui.features.audio import (
    CUSTOM_AUDIO_EXTENSIONS,
    VOICE_MODE_NONE,
    VOICE_MODE_TTS,
    VOICE_MODE_UPLOAD,
)


def render_voice_mode(saved_voice_mode, *, saved_tts_server, tr):
    """Render the active narration mode, keeping legacy no-voice configs."""
    if not isinstance(saved_voice_mode, str) or saved_voice_mode not in {
        VOICE_MODE_TTS,
        VOICE_MODE_UPLOAD,
        VOICE_MODE_NONE,
    }:
        saved_voice_mode = (
            VOICE_MODE_NONE
            if saved_tts_server == voice.NO_VOICE_NAME
            else VOICE_MODE_TTS
        )
    voice_mode_options = [VOICE_MODE_TTS, VOICE_MODE_UPLOAD, VOICE_MODE_NONE]
    voice_mode_labels = {
        VOICE_MODE_TTS: tr("Automatic Voiceover"),
        VOICE_MODE_UPLOAD: tr("Upload Voiceover"),
        VOICE_MODE_NONE: tr("No Voiceover"),
    }
    voice_mode = stable_segmented_control(
        tr("Voiceover Mode"),
        options=voice_mode_options,
        default_value=saved_voice_mode,
        key="voice_mode_control",
        format_func=lambda value: voice_mode_labels[value],
        width="stretch",
    )
    _set_runtime_config("ui", "voice_mode", voice_mode)
    return voice_mode


def render_uploaded_voiceover(params, voice_volume_options, *, tr):
    custom_audio_file_types = sorted(
        extension.removeprefix(".") for extension in CUSTOM_AUDIO_EXTENSIONS
    )
    uploaded_audio_file = st.file_uploader(
        tr("Upload Voiceover File"),
        type=custom_audio_file_types
        + [file_type.upper() for file_type in custom_audio_file_types],
        accept_multiple_files=False,
        key=upload_widget_key("custom_audio_file_uploader"),
        help=tr("Upload Voiceover File Help"),
    )
    params.voice_volume = stable_selectbox(
        tr("Voiceover Volume"),
        options=voice_volume_options,
        default_value=_saved_ui_choice("voice_volume", voice_volume_options, 1.0),
        key="voice_volume_select",
        format_func=lambda value: f"{int(value * 100)}%",
        help=tr("Voiceover Volume Help"),
    )
    _set_runtime_config("ui", "voice_volume", params.voice_volume)
    if uploaded_audio_file:
        st.audio(uploaded_audio_file, format="audio/mp3")
        st.info(
            tr(
                "Custom audio will be used directly. TTS synthesis will be skipped for this task."
            )
        )
    return uploaded_audio_file
