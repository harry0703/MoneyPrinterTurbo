from webui.settings.provider_manager import llm_selector_sections, provider_option_statuses
from app.providers.tts.registry import (
    TTS_MODEL_CHOICES,
    TTS_PROVIDER_REGISTRY,
    qualified_provider_id,
    TTS_PROVIDER_GROUPS,
    TTS_PROVIDER_LABELS,
    configured_tts_providers,
    tts_model_descriptions,
    effective_tts_model_choices,
)
from webui.features.audio.tts_providers import remember_tts_voice


def test_tts_registry_groups_cover_every_provider_once():
    ids = [provider for _, providers in TTS_PROVIDER_GROUPS for provider in providers]
    assert len(ids) == len(set(ids))
    assert set(ids) == set(TTS_PROVIDER_LABELS)


def test_tts_readiness_handles_required_fields_and_shared_keys():
    sections = {
        "app": {"gemini_api_key": "shared", "minimax_api_key": "shared"},
        "azure": {"speech_key": "key"},
        "voxcpm": {"api_key": "key", "model_id": "model"},
        "kokoro": {"base_url": "http://localhost:8880/v1", "model_id": "kokoro"},
        "siliconflow": {"api_key": "  "},
    }
    configured = configured_tts_providers(sections, {"ELEVENLABS_API_KEY": "env"})
    assert set(configured) == {"gemini-tts", "minimax-tts", "elevenlabs", "voxcpm", "kokoro"}
    statuses, notes = provider_option_statuses(
        TTS_PROVIDER_LABELS, configured, "Configured", "Not configured",
        optional=("azure-tts-v1",),
    )
    assert "azure-tts-v1" not in statuses and "azure-tts-v1" not in notes
    assert notes["azure-tts-v2"] == "Not configured"


def test_tts_self_hosted_readiness_accepts_legacy_configs_with_implicit_models():
    sections = {
        "chatterbox": {"base_url": "http://chatterbox:8000/v1"},
        "kokoro": {"base_url": "http://kokoro:8880/v1", "model_id": ""},
        "voxcpm": {"api_key": "key"},
    }
    assert configured_tts_providers(sections, {}) == ("chatterbox", "kokoro")


def test_llm_selector_does_not_reorder_by_readiness():
    providers = ["openai", "ollama", "hiapi", "openai_codex", "unknown"]
    groups = llm_selector_sections(providers)
    assert [group for group, _ in groups] == [
        "Provider Official", "Provider Account", "Provider Gateway", "Provider Local",
    ]
    assert set(provider for _, ids in groups for provider in ids) == set(providers)


def test_remember_tts_voice_keeps_provider_choices_independent():
    original = {"azure-tts-v1": "en-US-JennyNeural-Female"}
    remembered = remember_tts_voice(original, "elevenlabs", "elevenlabs:id:Name")
    assert remembered == {
        "azure-tts-v1": "en-US-JennyNeural-Female",
        "elevenlabs": "elevenlabs:id:Name",
    }
    assert original == {"azure-tts-v1": "en-US-JennyNeural-Female"}
    assert remember_tts_voice(remembered, "elevenlabs", "") == remembered
    assert remember_tts_voice(remembered, "unknown", "invalid") == remembered
    assert remember_tts_voice(remembered, "azure-tts-v1", "removed:opaque") == remembered
    assert remember_tts_voice(remembered, "elevenlabs", "kokoro:af_heart") == remembered
    assert remember_tts_voice(remembered, "elevenlabs", "   ") == remembered


def test_tts_descriptions_show_provider_model_not_voice_id():
    models = tts_model_descriptions({"minimax_tts": {"model_id": "speech-test", "voice_id": "voice-a"}})
    assert models["minimax-tts"] == "speech-test"
    assert models["elevenlabs"] == "eleven_multilingual_v2"
    assert "azure-tts-v1" not in models
    assert "siliconflow" not in models


def test_explicit_tts_groups_preserve_registry_order_and_filter():
    from webui.settings.provider_manager import provider_sections
    assert provider_sections(
        TTS_PROVIDER_LABELS, TTS_PROVIDER_LABELS, {"elevenlabs", "kokoro"}, "kokoro",
        configured_only=True, explicit_groups=TTS_PROVIDER_GROUPS,
    ) == [
        ("TTS Cloud Providers", ["elevenlabs"]),
        ("TTS Self Hosted", ["kokoro"]),
    ]


def test_effective_model_choices_do_not_mutate_old_configuration():
    settings = {"minimax_tts": {"model_id": "obsolete"}, "elevenlabs": {"model_id": "eleven_v3"}}
    choices = {
        "minimax-tts": ("minimax_tts", "model_id", ("speech-2.8-hd",), "speech-2.8-hd"),
        "elevenlabs": ("elevenlabs", "model_id", ("eleven_multilingual_v2", "eleven_v3"), "eleven_multilingual_v2"),
    }
    assert effective_tts_model_choices(settings, choices) == {
        "minimax-tts": "speech-2.8-hd", "elevenlabs": "eleven_v3",
    }
    assert settings["minimax_tts"]["model_id"] == "obsolete"


def test_registry_preserves_tts_order_and_qualified_voice_identity():
    assert tuple(TTS_PROVIDER_LABELS) == (
        "azure-tts-v1", "azure-tts-v2", "siliconflow", "gemini-tts",
        "mimo-tts", "minimax-tts", "elevenlabs", "fish_audio",
        "voxcpm", "aniwaffle", "useapi-kling", "useapi-vids", "useapi-minimax", "useapi-mureka",
        "chatterbox", "kokoro",
    )
    for provider in TTS_PROVIDER_REGISTRY:
        if provider.voice_prefix:
            assert qualified_provider_id(f"{provider.voice_prefix}:opaque:Male-V2") == provider.provider_id
    assert qualified_provider_id("unknown:opaque") is None
    assert qualified_provider_id("en-US-AriaNeural-Female") is None


def test_malformed_tts_fields_are_not_reported_as_configured():
    sections = {
        "azure": {"speech_key": ["invalid"], "speech_region": "eastus"},
        "minimax_tts": {"api_key": {"bad": "type"}},
        "app": {"minimax_api_key": "shared", "gemini_api_key": 123},
        "elevenlabs": {"api_key": ""},
        "kokoro": {"base_url": True},
    }
    assert configured_tts_providers(sections, {"ELEVENLABS_API_KEY": "env"}) == ("elevenlabs",)


def test_registered_model_choices_have_valid_defaults():
    for section, field, choices, default in TTS_MODEL_CHOICES.values():
        assert section and field
        assert default in choices
    assert set(TTS_MODEL_CHOICES) == {"minimax-tts", "elevenlabs", "fish_audio", "aniwaffle"}


def test_restore_rejects_unknown_active_provider_without_rejecting_legacy_voices():
    from webui.features.audio.tts_providers import unavailable_restored_provider

    assert unavailable_restored_provider({"video_source": "removed"}) == "material"
    assert unavailable_restored_provider({"video_source": ["pexels"]}) == "material"
    assert unavailable_restored_provider({"voice_name": "removed:opaque"}) == "tts"
    assert unavailable_restored_provider({"voice_name": "kokoro:opaque"}) is None
    assert unavailable_restored_provider({"voice_name": "en-US-AriaNeural-Female"}) is None
    assert unavailable_restored_provider({
        "voice_name": "removed:opaque", "custom_audio_file": "existing.mp3"
    }) is None
    assert unavailable_restored_provider({"video_source": "local"}) is None
    assert unavailable_restored_provider({}) is None


def test_tts_registry_and_synthesis_dispatch_cover_same_providers():
    from app.services.voice import SYNTHESIZERS

    assert set(SYNTHESIZERS) == set(TTS_PROVIDER_LABELS)
    assert all(callable(synthesize) for synthesize in SYNTHESIZERS.values())
