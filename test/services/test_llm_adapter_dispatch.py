"""A misspelled adapter must never send credentials to a fallback transport."""

from dataclasses import replace
from unittest.mock import patch

import pytest

from app.models.llm_provider import LLM_PROVIDER_REGISTRY, get_llm_provider
from app.providers.llm.adapters import openai as openai_adapter
from app.services import llm


def test_unknown_adapter_fails_before_network_request():
    provider = replace(get_llm_provider("openai"), adapter="unknown_adapter")
    with (
        patch.object(llm, "get_llm_provider", return_value=provider),
        patch.object(openai_adapter, "OpenAI") as client,
    ):
        result = llm._generate_response(
            "test",
            app_config={"llm_provider": "openai", "openai_api_key": "test-key"},
        )
    assert result.startswith("Error:")
    assert "unsupported LLM adapter" in result
    assert "test-key" not in result
    client.assert_not_called()


@pytest.mark.parametrize("provider", LLM_PROVIDER_REGISTRY, ids=lambda provider: provider.provider_id)
def test_every_registered_llm_dispatches_to_a_real_adapter(provider):
    from app.services import chatgpt_oauth, codex_oauth

    settings = {
        "llm_provider": provider.provider_id,
        provider.config_key("api_key"): "fixture-key",
        provider.config_key("model_name"): "fixture-model",
        provider.config_key("base_url"): "https://fixture.example/v1",
    }
    for field in provider.extra_fields:
        settings[provider.config_key(field.config_suffix)] = field.default_value or "fixture"
    with (
        patch.object(llm.qwen, "generate", return_value="OK") as qwen,
        patch.object(llm.gemini, "generate", return_value="OK") as gemini,
        patch.object(llm.litellm, "generate", return_value="OK") as litellm,
        patch.object(llm.claude_code, "generate", return_value="OK") as claude,
        patch.object(codex_oauth, "generate_text", return_value="OK") as codex,
        patch.object(chatgpt_oauth, "generate_text", return_value="OK") as chatgpt,
        patch.object(openai_adapter, "generate", return_value="OK") as openai,
    ):
        result = llm._generate_response("fixture", app_config=settings)
    adapters = {
        "qwen": qwen, "gemini": gemini, "litellm": litellm,
        "claude_code": claude, "openai_codex": codex, "openai_chatgpt": chatgpt,
        **{adapter: openai for adapter in openai_adapter.ADAPTERS},
    }
    assert result == "OK"
    selected = adapters[provider.adapter]
    selected.assert_called_once()
    assert sum(mock.call_count for mock in (qwen, gemini, litellm, claude, codex, chatgpt, openai)) == 1
    if provider.adapter in {"openai_codex", "openai_chatgpt"}:
        assert selected.call_args.args[:2] == ("fixture", "fixture-model")
        assert selected.call_args.args[2] > 0
    else:
        arguments = selected.call_args.kwargs
        assert arguments["prompt"] == "fixture"
        assert arguments["model_name"] == "fixture-model"
        assert arguments["llm_provider"] == provider.provider_id
        if provider.adapter != "claude_code":
            assert arguments["base_url"] == "https://fixture.example/v1"
        if provider.adapter not in {"claude_code", "litellm"}:
            expected_key = "ollama" if provider.provider_id == "ollama" else "fixture-key"
            assert arguments["api_key"] == expected_key
        if provider.adapter in openai_adapter.ADAPTERS:
            assert arguments["adapter"] == provider.adapter
