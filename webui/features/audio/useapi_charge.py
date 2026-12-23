"""Charge confirmations for useapi.net narration, voice previews and music."""

import hashlib

import streamlit as st

from app.config import config
from app.services import useapi_audio, useapi_audio_billing as billing, useapi_music
from webui.core.settings import credential_signature


VOICE_CHARGE_KEY = "useapi_voice_confirm_charge"
MUSIC_CHARGE_KEY = "useapi_music_confirm_charge"


def voice_charge_scope(params, settings):
    """A changed account, voice, script or video count needs a new confirmation."""
    script = str(params.video_script or "").strip()
    return (
        credential_signature(useapi_audio.get_api_key(settings)), params.voice_name,
        hashlib.sha256(script.encode("utf-8")).hexdigest(), params.video_count,
    )


def music_charge_scope(params, settings):
    """Every output video makes one request, so the count is part of the charge."""
    return (
        credential_signature(useapi_audio.get_api_key(settings)),
        useapi_music.model_choice(settings), params.video_count,
    )


def charge_confirmed(state, key, scope):
    return bool(state.get(key)) and state.get(f"{key}_scope") == scope


def _render_confirmation(key, scope, label, help_text):
    if st.session_state.get(f"{key}_scope") != scope:
        st.session_state[key] = False
        st.session_state[f"{key}_scope"] = scope
    st.checkbox(label, key=key, help=help_text)
    return charge_confirmed(st.session_state, key, scope)


def render_voice_charge_confirmation(params, *, tr):
    """Return whether previews may run; a voice without a charge needs no consent."""
    if not billing.voice_requires_confirmation(params.voice_name):
        return True
    settings = config.snapshot_config_with_pending(config.app)
    service = billing.VOICE_LABELS[billing.voice_provider(params.voice_name)]
    return _render_confirmation(
        VOICE_CHARGE_KEY, voice_charge_scope(params, settings),
        tr("Confirm useapi.net Voice Charge").format(service=service),
        tr("Confirm useapi.net Voice Charge Help"),
    )


def render_music_charge_confirmation(params, *, tr):
    """Ask once per account, model and video count; the model must be valid."""
    settings = config.snapshot_config_with_pending(config.app)
    if not billing.music_requires_confirmation(settings):
        return
    service_id = useapi_music.model_choice(settings).partition(":")[0]
    _render_confirmation(
        MUSIC_CHARGE_KEY, music_charge_scope(params, settings),
        tr("Confirm useapi.net Music Charge").format(
            service=useapi_music.SERVICES[service_id].label, count=params.video_count,
        ),
        tr("Confirm useapi.net Music Charge Help"),
    )
