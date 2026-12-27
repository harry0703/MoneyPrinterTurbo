"""Which useapi.net audio spends the user's credits, and what a confirmation covers."""

import hashlib
import json

from app.config import config
from app.services import bgm, useapi_audio, useapi_music, voice


# Kling charges no credits for text-to-speech on any plan. The other voices use
# the plan allowance, credits or Gold of the connected account.
VOICE_LABELS = {
    "useapi-kling": "Kling",
    "useapi-vids": "Google Vids",
    "useapi-minimax": "MiniMax",
    "useapi-mureka": "Mureka",
}
FREE_VOICE_PROVIDERS = frozenset({"useapi-kling"})
FREE_MUSIC_MODELS = frozenset({"acemusic:ace-step-1.5-xl"})


def voice_provider(voice_name):
    """The useapi.net voice provider behind ``voice_name``, or an empty string."""
    provider = voice.infer_tts_provider(voice_name)
    return provider if provider in VOICE_LABELS else ""


def voice_requires_confirmation(voice_name):
    provider = voice_provider(voice_name)
    return bool(provider) and provider not in FREE_VOICE_PROVIDERS


def uses_music(params):
    """Whether the task requests a track; a silent one is never generated."""
    return params.bgm_type == "useapi" and bgm.should_use_bgm(
        params.bgm_type, params.bgm_volume
    )


def music_requires_confirmation(settings=None):
    return useapi_music.model_choice(settings) not in FREE_MUSIC_MODELS


def charge_signature(params, settings=None):
    """Digest of the account and music model the task was submitted with.

    The worker reads the live settings, so it compares this before it starts: a
    queued task must not spend the credits of an account or model chosen later.
    """
    settings = config.app if settings is None else settings
    payload = [useapi_audio.get_api_key(settings)]
    if uses_music(params):
        payload.append(
            str(settings.get("useapi_music_model") or "").strip()
            or useapi_music.DEFAULT_MODEL
        )
    return hashlib.sha256(json.dumps(payload).encode()).hexdigest()
