"""Offline boundary tests for provider contracts, not live service availability."""

from copy import deepcopy
from unittest.mock import Mock

import pytest

from app.providers.tts.registry import (
    DEFAULT_TTS_PROVIDER_ID,
    TTS_PROVIDER_LABELS,
    configured_tts_providers,
    qualified_provider_id,
    resolve_fallback_credential,
)
from webui.features.audio.voice_catalog import refresh_voice_catalog


# Independent examples verify that every declared TTS service has a usable
# configuration path. A new provider must supply its own representative input.
TTS_SETTINGS = {
    "azure-tts-v2": {"azure": {"speech_key": "fixture", "speech_region": "eastus"}},
    "siliconflow": {"siliconflow": {"api_key": "fixture"}},
    "gemini-tts": {"app": {"gemini_api_key": "fixture"}},
    "mimo-tts": {"app": {"mimo_api_key": "fixture"}},
    "minimax-tts": {"minimax_tts": {"api_key": "fixture"}},
    "elevenlabs": {"elevenlabs": {"api_key": "fixture"}},
    "fish_audio": {"fish_audio": {"api_key": "fixture"}},
    "voxcpm": {"voxcpm": {"api_key": "fixture", "model_id": "fixture-model"}},
    "aniwaffle": {"aniwaffle": {"api_key": "fixture"}},
    "useapi-kling": {"app": {"useapi_api_token": "fixture"}},
    "useapi-vids": {"app": {"useapi_api_token": "fixture"}},
    "useapi-minimax": {"app": {"useapi_api_token": "fixture"}},
    "useapi-mureka": {"app": {"useapi_api_token": "fixture"}},
    "chatterbox": {"chatterbox": {"base_url": "http://localhost:8000/v1"}},
    "kokoro": {"kokoro": {"base_url": "http://localhost:8880/v1"}},
}


def test_readiness_examples_cover_all_registered_tts_services():
    assert set(TTS_SETTINGS) == set(TTS_PROVIDER_LABELS) - {DEFAULT_TTS_PROVIDER_ID}
    assert configured_tts_providers({}, {}) == ()


@pytest.mark.parametrize("provider,sections", TTS_SETTINGS.items())
def test_tts_readiness_requires_each_configured_field(provider, sections):
    original = deepcopy(sections)
    # One useapi.net token configures all four of its voice services.
    useapi = ("useapi-kling", "useapi-vids", "useapi-minimax", "useapi-mureka")
    expected = useapi if provider in useapi else (provider,)
    assert configured_tts_providers(sections, {}) == expected
    for section, fields in sections.items():
        for field in fields:
            for invalid in (None, "", "  ", 42, ["fixture"], {"bad": "type"}):
                changed = deepcopy(sections)
                changed[section][field] = invalid
                assert provider not in configured_tts_providers(changed, {})
            changed = deepcopy(sections)
            del changed[section][field]
            assert provider not in configured_tts_providers(changed, {})
    assert sections == original


@pytest.mark.parametrize("dedicated,shared,environment,expected", [
    (" dedicated ", "shared", "env", "dedicated"),
    ("", " shared ", "env", "shared"),
    (None, None, " env ", "env"),
    ("  ", "", "", ""),
    (["invalid"], "shared", "env", ""),
    ("", {"bad": "type"}, "env", ""),
    ("", "", 42, ""),
])
def test_minimax_credential_precedence_never_bypasses_malformed_value(
    dedicated, shared, environment, expected
):
    sections = {
        "minimax_tts": {"api_key": dedicated},
        "app": {"minimax_api_key": shared},
    }
    environ = {"MINIMAX_API_KEY": environment}
    assert resolve_fallback_credential("minimax-tts", sections, environ) == expected
    assert ("minimax-tts" in configured_tts_providers(sections, environ)) == bool(expected)


@pytest.mark.parametrize("provider,section,env_key", [
    ("elevenlabs", "elevenlabs", "ELEVENLABS_API_KEY"),
    ("fish_audio", "fish_audio", "FISH_API_KEY"),
    ("aniwaffle", "aniwaffle", "ANIWAFFLE_API_KEY"),
])
def test_environment_credential_fallback_matches_readiness(provider, section, env_key):
    environ = {env_key: " env "}
    for value, expected in [(None, "env"), ("", "env"), (" local ", "local"), (False, "")]:
        sections = {section: {"api_key": value}}
        assert resolve_fallback_credential(provider, sections, environ) == expected
        assert (provider in configured_tts_providers(sections, environ)) == bool(expected)


@pytest.mark.parametrize("value", [None, 42, [], {}, "", "unknown:opaque"])
def test_unqualified_or_unknown_voice_is_not_a_qualified_provider(value):
    assert qualified_provider_id(value) is None


def test_catalog_initial_failure_empty_success_and_later_recovery():
    load = Mock(side_effect=[None, [], ["opaque:id"], None])
    failed = refresh_voice_catalog(None, load)
    assert failed == {"voices": (), "unavailable": True}
    assert refresh_voice_catalog(failed, load) is failed
    assert load.call_count == 1

    empty = refresh_voice_catalog(failed, load, force=True)
    assert empty == {"voices": (), "unavailable": False}
    recovered = refresh_voice_catalog(empty, load, force=True)
    assert recovered == {"voices": ("opaque:id",), "unavailable": False}
    unavailable = refresh_voice_catalog(recovered, load, force=True)
    assert unavailable == {"voices": ("opaque:id",), "unavailable": True}
    assert recovered == {"voices": ("opaque:id",), "unavailable": False}
    assert load.call_count == 4
