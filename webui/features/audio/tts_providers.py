"""WebUI session helpers for TTS selection."""

from app.providers.tts.registry import TTS_PROVIDER_LABELS, qualified_provider_id
from app.providers.material.registry import SUPPORTED_VIDEO_SOURCES


def remember_tts_voice(remembered, provider, voice_name):
    """Store a stable voice ID per provider without mutating the caller's map."""
    result = dict(remembered)
    if provider in TTS_PROVIDER_LABELS and isinstance(voice_name, str) and voice_name.strip():
        if ":" in voice_name and qualified_provider_id(voice_name) != provider:
            return result
        result[provider] = voice_name
    return result


def unavailable_restored_provider(params):
    """Reject unsupported active providers before mutating any widget state."""
    source = params.get("video_source")
    if source and (not isinstance(source, str) or source not in SUPPORTED_VIDEO_SOURCES):
        return "material"
    voice_name = params.get("voice_name")
    if (
        not params.get("custom_audio_file")
        and isinstance(voice_name, str)
        and ":" in voice_name
        and qualified_provider_id(voice_name) is None
    ):
        return "tts"
    return None
