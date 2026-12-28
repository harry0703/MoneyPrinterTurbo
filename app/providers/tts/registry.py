"""Ordered TTS declarations shared by synthesis and WebUI.

No Streamlit, SDK initialization or network calls belong in this module.
"""

from dataclasses import dataclass


DEFAULT_TTS_PROVIDER_ID = "azure-tts-v1"
MIMO_DEFAULT_TTS_MODEL = "mimo-v2.5-tts"
GEMINI_TTS_MODEL = "gemini-3.8-flash-lite-tts"
ELEVENLABS_TTS_DEFAULT_MODEL = "eleven_multilingual_v2"
DEFAULT_CHATTERBOX_MODEL = "chatterbox"
DEFAULT_KOKORO_MODEL = "kokoro"
MINIMAX_TTS_DEFAULT_MODEL = "speech-2.8-hd"
MINIMAX_TTS_MODELS = (
    "speech-2.8-hd", "speech-2.8-turbo", "speech-2.6-hd", "speech-2.6-turbo",
    "speech-02-hd", "speech-02-turbo", "speech-01-hd", "speech-01-turbo",
)
# Fish Audio supported models. "s2.1-pro-free" is the earlier free tier,
# replaced by "s3-pro-free"; it stays accepted for existing configs.
FISH_AUDIO_MODELS = ("s3-pro-free", "s3-pro", "s2.1-pro-free", "s2.1-pro", "s2-pro")
FISH_AUDIO_DEFAULT_MODEL = "s3-pro-free"
ANIWAFFLE_DEFAULT_MODEL = "waffle:0.1-flash-preview"
ANIWAFFLE_STEREO_MODEL = "waffle:0.1-stereo-preview"


@dataclass(frozen=True, slots=True)
class TTSProviderSpec:
    provider_id: str
    label: str
    group: str
    voice_prefix: str = ""
    required_fields: tuple[tuple[str, str], ...] = ()
    credential_fields: tuple[tuple[str, str], ...] = ()
    credential_env: str = ""
    model_field: tuple[str, str] | None = None
    default_model: str = ""
    model_choices: tuple[str, ...] = ()
    speed_help: str = ""


TTS_PROVIDER_REGISTRY = (
    TTSProviderSpec(
        DEFAULT_TTS_PROVIDER_ID, "Microsoft Edge TTS", "TTS No Key Required",
    ),
    TTSProviderSpec(
        "azure-tts-v2", "Azure Speech", "TTS Cloud Providers",
        required_fields=(("azure", "speech_region"), ("azure", "speech_key")),
    ),
    TTSProviderSpec(
        "siliconflow", "SiliconFlow", "TTS Cloud Providers", "siliconflow",
        required_fields=(("siliconflow", "api_key"),),
    ),
    TTSProviderSpec(
        "gemini-tts", "Google Gemini TTS", "TTS Cloud Providers", "gemini",
        required_fields=(("app", "gemini_api_key"),),
        default_model=GEMINI_TTS_MODEL,
        speed_help="Gemini TTS Speed Not Supported",
    ),
    TTSProviderSpec(
        "mimo-tts", "Xiaomi MiMo TTS", "TTS Cloud Providers", "mimo",
        required_fields=(("app", "mimo_api_key"),),
        model_field=("app", "mimo_tts_model_name"), default_model=MIMO_DEFAULT_TTS_MODEL,
        speed_help="MiMo TTS Speed Not Supported",
    ),
    TTSProviderSpec(
        "minimax-tts", "MiniMax Speech", "TTS Cloud Providers", "minimax",
        credential_fields=(("minimax_tts", "api_key"), ("app", "minimax_api_key")),
        credential_env="MINIMAX_API_KEY",
        model_field=("minimax_tts", "model_id"), default_model=MINIMAX_TTS_DEFAULT_MODEL,
        model_choices=MINIMAX_TTS_MODELS,
    ),
    TTSProviderSpec(
        "elevenlabs", "ElevenLabs", "TTS Cloud Providers", "elevenlabs",
        credential_fields=(("elevenlabs", "api_key"),), credential_env="ELEVENLABS_API_KEY",
        model_field=("elevenlabs", "model_id"), default_model=ELEVENLABS_TTS_DEFAULT_MODEL,
        model_choices=(ELEVENLABS_TTS_DEFAULT_MODEL, "eleven_flash_v2_5", "eleven_v3"),
    ),
    TTSProviderSpec(
        "fish_audio", "Fish Audio", "TTS Cloud Providers", "fish_audio",
        credential_fields=(("fish_audio", "api_key"),), credential_env="FISH_API_KEY",
        model_field=("fish_audio", "model"), default_model=FISH_AUDIO_DEFAULT_MODEL,
        model_choices=FISH_AUDIO_MODELS,
    ),
    TTSProviderSpec(
        "voxcpm", "VoxCPM", "TTS Cloud Providers", "voxcpm",
        required_fields=(("voxcpm", "api_key"), ("voxcpm", "model_id")),
        model_field=("voxcpm", "model_id"), speed_help="VoxCPM Speed Not Supported",
    ),
    TTSProviderSpec(
        "aniwaffle", "Aniwaffle", "TTS Cloud Providers", "aniwaffle",
        credential_fields=(("aniwaffle", "api_key"),), credential_env="ANIWAFFLE_API_KEY",
        model_field=("aniwaffle", "model_id"), default_model=ANIWAFFLE_DEFAULT_MODEL,
        model_choices=(ANIWAFFLE_DEFAULT_MODEL, "waffle:0.1-preview", ANIWAFFLE_STEREO_MODEL),
        speed_help="Aniwaffle Speed Not Supported",
    ),
    # All four run on the user's own accounts through useapi.net with one token,
    # shared with the useapi.net video, image and background music sources.
    # "useapi-minimax" is the user's Hailuo/MiniMax web account, separate from
    # "minimax-tts", which uses a MiniMax developer API key.
    TTSProviderSpec(
        "useapi-kling", "Kling TTS (useapi.net)", "TTS Cloud Providers", "useapi-kling",
        credential_fields=(("app", "useapi_api_token"),), credential_env="USEAPI_TOKEN",
    ),
    TTSProviderSpec(
        "useapi-vids", "Google Vids Voices (useapi.net)", "TTS Cloud Providers", "useapi-vids",
        credential_fields=(("app", "useapi_api_token"),), credential_env="USEAPI_TOKEN",
        speed_help="Google Vids Speed Not Supported",
    ),
    TTSProviderSpec(
        "useapi-minimax", "MiniMax Voices (useapi.net)", "TTS Cloud Providers", "useapi-minimax",
        credential_fields=(("app", "useapi_api_token"),), credential_env="USEAPI_TOKEN",
    ),
    TTSProviderSpec(
        "useapi-mureka", "Mureka Voices (useapi.net)", "TTS Cloud Providers", "useapi-mureka",
        credential_fields=(("app", "useapi_api_token"),), credential_env="USEAPI_TOKEN",
        speed_help="Mureka Speed Not Supported",
    ),
    TTSProviderSpec(
        "chatterbox", "Chatterbox", "TTS Self Hosted", "chatterbox",
        required_fields=(("chatterbox", "base_url"),),
        model_field=("chatterbox", "model_id"), default_model=DEFAULT_CHATTERBOX_MODEL,
    ),
    TTSProviderSpec(
        "kokoro", "Kokoro", "TTS Self Hosted", "kokoro",
        required_fields=(("kokoro", "base_url"),),
        model_field=("kokoro", "model_id"), default_model=DEFAULT_KOKORO_MODEL,
    ),
)

TTS_PROVIDERS = {provider.provider_id: provider for provider in TTS_PROVIDER_REGISTRY}
TTS_PROVIDER_LABELS = {provider.provider_id: provider.label for provider in TTS_PROVIDER_REGISTRY}
TTS_PROVIDER_GROUPS = tuple(
    (group, tuple(provider.provider_id for provider in TTS_PROVIDER_REGISTRY if provider.group == group))
    for group in dict.fromkeys(provider.group for provider in TTS_PROVIDER_REGISTRY)
)
_PREFIX_PROVIDERS = {
    provider.voice_prefix: provider.provider_id
    for provider in TTS_PROVIDER_REGISTRY if provider.voice_prefix
}
if len(TTS_PROVIDERS) != len(TTS_PROVIDER_REGISTRY):
    raise RuntimeError("duplicate TTS provider id")
if len(_PREFIX_PROVIDERS) != sum(bool(provider.voice_prefix) for provider in TTS_PROVIDER_REGISTRY):
    raise RuntimeError("duplicate TTS voice prefix")

TTS_MODEL_CHOICES = {
    provider.provider_id: (*provider.model_field, provider.model_choices, provider.default_model)
    for provider in TTS_PROVIDER_REGISTRY if provider.model_field and provider.model_choices
}
TTS_CONFIG_SECTIONS = tuple(dict.fromkeys(
    section
    for provider in TTS_PROVIDER_REGISTRY
    for section, _ in (
        *provider.required_fields, *provider.credential_fields,
        *((provider.model_field,) if provider.model_field else ()),
    )
))


def qualified_provider_id(value: str | None) -> str | None:
    """Identify a qualified legacy voice without rewriting its opaque value."""
    if not isinstance(value, str):
        return None
    prefix, separator, _ = value.partition(":")
    return _PREFIX_PROVIDERS.get(prefix) if separator else None


def _configured_text(value):
    return value.strip() if isinstance(value, str) else ""


def resolve_fallback_credential(provider_id, sections, environ) -> str:
    """Resolve the declared dedicated/shared/environment priority without coercion.

    A malformed earlier value is not equivalent to an absent credential.
    Never silently send a different key when the user configured the wrong type.
    """
    spec = TTS_PROVIDERS[provider_id]
    candidates = [
        sections.get(section, {}).get(key)
        for section, key in spec.credential_fields
    ]
    if spec.credential_env:
        candidates.append(environ.get(spec.credential_env))
    for candidate in candidates:
        if candidate is not None and not isinstance(candidate, str):
            return ""
        if key := _configured_text(candidate):
            return key
    return ""


def configured_tts_providers(sections, environ):
    """Local readiness, not an authenticated connection test."""
    def value(section, key):
        return sections.get(section, {}).get(key)

    configured = []
    for provider in TTS_PROVIDER_REGISTRY:
        # Edge has no configuration requirement and is displayed separately.
        if not (provider.required_fields or provider.credential_fields):
            continue
        if not all(_configured_text(value(section, key)) for section, key in provider.required_fields):
            continue
        if provider.credential_fields and not resolve_fallback_credential(
            provider.provider_id, sections, environ
        ):
            continue
        configured.append(provider.provider_id)
    return tuple(configured)


def tts_model_descriptions(sections):
    """Resolve the provider-wide model without contacting a remote service."""
    result = {}
    for provider in TTS_PROVIDER_REGISTRY:
        if provider.model_field:
            section, key = provider.model_field
            result[provider.provider_id] = (
                _configured_text(sections.get(section, {}).get(key)) or provider.default_model
            )
        elif provider.default_model:
            result[provider.provider_id] = provider.default_model
    return result


def effective_tts_model_choices(sections, choices):
    """Resolve exactly the choices exposed by the settings model selectors."""
    result = {}
    for provider, (section, field, options, default) in choices.items():
        value = sections.get(section, {}).get(field)
        result[provider] = value if value in options else default
    return result
