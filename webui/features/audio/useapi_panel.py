"""Creation-page voice lists and the Kling emotion choice for the useapi.net voices."""

import streamlit as st

from app.config import config
from app.providers.tts import useapi
from app.services import useapi_audio
from webui.core.settings import _set_runtime_config, credential_signature
from webui.core.widgets import stable_selectbox
from webui.features.audio.voice_catalog import refresh_voice_catalog


def _with_saved_voice(values, saved_voice, identity):
    """Offer the saved ID itself in place of the catalog entry of the same voice.

    The CLI and older tasks may hold a shorter ID (``useapi-vids:Holt``), and a
    provider may rename a voice; neither may change the user's selection.
    """
    wanted = identity(saved_voice)
    return [saved_voice if wanted and identity(value) == wanted else value for value in values]


def get_useapi_vids_voice_options(saved_voice):
    """The fixed Google Vids voices; no request and no token needed."""
    return _with_saved_voice(
        useapi.get_vids_voices(), saved_voice, useapi.parse_vids_voice_name
    )


def _get_catalog_voice_options(
    service, load, voice_id, parse_voice, saved_voice, *, warning, tr
):
    """Return the voice IDs and the catalog entries of a voice list read from the account.

    The list is read once per token and session.  A failed request keeps the
    last complete list; the saved voice stays offered either way.
    """
    api_token = useapi_audio.get_api_key(config.snapshot_config_with_pending(config.app))
    refresh = st.button(
        tr("Refresh Voice Catalog"), key=f"refresh_useapi_{service}_voice_catalog",
        icon=":material/refresh:", disabled=not api_token,
    )
    catalog = {"voices": (), "unavailable": True}
    if api_token:
        cache_key = f"useapi_{service}_voices_{credential_signature(api_token)}"
        catalog = refresh_voice_catalog(
            st.session_state.get(cache_key),
            lambda: load(api_token),
            force=refresh,
        )
        st.session_state[cache_key] = catalog
        if catalog["unavailable"]:
            st.warning(tr(warning))
    entries = list(catalog["voices"])
    voices = _with_saved_voice([voice_id(entry) for entry in entries], saved_voice, parse_voice)
    # A complete list can still miss a valid saved voice (a cloned voice used
    # from the CLI), so it stays selectable whether or not the list loaded.
    if parse_voice(saved_voice) and saved_voice not in voices:
        voices.insert(0, saved_voice)
    return voices, entries


def get_useapi_kling_voice_options(saved_voice, *, tr):
    """Return the Kling voice IDs and the catalog entries behind them."""
    return _get_catalog_voice_options(
        "kling", useapi.get_kling_voice_catalog, useapi.kling_voice_id,
        useapi.parse_kling_speaker_id, saved_voice,
        warning="Kling Voices Unavailable", tr=tr,
    )


def get_useapi_minimax_voice_options(saved_voice, *, tr):
    """Return the MiniMax voice IDs read from the user's MiniMax account."""
    voices, _entries = _get_catalog_voice_options(
        "minimax", useapi.get_minimax_voice_catalog, useapi.minimax_voice_id,
        useapi.parse_minimax_voice_id, saved_voice,
        warning="useapi.net MiniMax Voices Unavailable", tr=tr,
    )
    return voices


def get_useapi_mureka_voice_options(saved_voice, *, tr):
    """Return the Mureka voice IDs read from the user's Mureka account."""
    voices, _entries = _get_catalog_voice_options(
        "mureka", useapi.get_mureka_voice_catalog, useapi.mureka_voice_id,
        useapi.parse_mureka_voice_id, saved_voice,
        warning="useapi.net Mureka Voices Unavailable", tr=tr,
    )
    return voices


def render_useapi_kling_emotion(entries, voice_name, *, tr):
    """Offer the selected Kling voice's emotions; Kling rejects other values."""
    speaker_id = useapi.parse_kling_speaker_id(voice_name)
    entry = next((item for item in entries if item["speaker_id"] == speaker_id), None)
    if entry is None:
        # Without the voice's catalog entry nothing is known about its
        # emotions, so the saved choice stays as it is.
        return
    settings = config.snapshot_config_with_pending(config.app)
    saved_emotion = str(settings.get("useapi_kling_tts_emotion", "") or "")
    emotion = ""
    if entry["emotions"]:
        default_label = tr("Kling Voice Emotion Default")
        emotion = stable_selectbox(
            tr("Kling Voice Emotion"),
            options=["", *entry["emotions"]],
            default_value=saved_emotion,
            key=f"useapi_kling_emotion_select_{speaker_id}",
            format_func=lambda value: value or default_label,
        )
    if emotion != saved_emotion:
        _set_runtime_config("app", "useapi_kling_tts_emotion", emotion)
