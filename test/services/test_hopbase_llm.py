"""Offline tests for the opt-in HopBase gateway."""

import json
import os
import tomllib
from pathlib import Path
from unittest.mock import patch

import httpx
import pytest
from openai import OpenAI

from app.models.llm_provider import LLM_PROVIDER_CATEGORIES, get_llm_provider
from app.providers.llm.adapters import openai as openai_adapter
from app.services import llm
from webui.settings.llm import get_llm_provider_tips


ROOT = Path(__file__).resolve().parents[2]


def test_hopbase_registry_and_example_config():
    provider = get_llm_provider("hopbase")
    assert provider.default_label == "HopBase"
    assert provider.adapter == "openai_compatible"
    assert provider.requires_api_key
    assert provider.api_key_url == "https://hop-base.com"
    assert provider.default_base_url == "https://api.hop-base.com/v1"
    assert provider.default_model == "gpt-5.4-mini"
    assert LLM_PROVIDER_CATEGORIES["hopbase"] == "gateway"

    with (ROOT / "config.example.toml").open("rb") as file:
        app = tomllib.load(file)["app"]
    assert app["llm_provider"] == "moonshot"
    for key in ("hopbase_api_key", "hopbase_base_url", "hopbase_model_name"):
        assert app[key] == ""


def test_hopbase_requires_its_own_key():
    with (
        patch.dict(os.environ, {"OPENAI_API_KEY": "unrelated-env-key"}),
        patch.object(openai_adapter, "OpenAI") as factory,
    ):
        result = llm._generate_response(
            "test",
            app_config={
                "llm_provider": "hopbase",
                "hopbase_api_key": "",
                "openai_api_key": "unrelated-config-key",
            },
        )
    assert "hopbase: api_key is not set" in result
    factory.assert_not_called()


@pytest.mark.parametrize(
    "content,finish_reason,error",
    [
        ("first\n\nsecond", "stop", None),
        ("", "stop", "empty text content"),
        ("partial", "length", "cut off"),
    ],
)
def test_hopbase_chat_completions(content, finish_reason, error):
    def respond(request):
        assert str(request.url) == "https://api.hop-base.com/v1/chat/completions"
        assert request.headers["Authorization"] == "Bearer synthetic-hopbase-key"
        assert json.loads(request.content) == {
            "model": "gpt-5.4-mini",
            "messages": [{"role": "user", "content": "test"}],
        }
        return httpx.Response(
            200,
            json={
                "id": "chatcmpl-test",
                "object": "chat.completion",
                "created": 0,
                "model": "gpt-5.4-mini",
                "choices": [
                    {
                        "index": 0,
                        "message": {"role": "assistant", "content": content},
                        "finish_reason": finish_reason,
                    }
                ],
            },
        )

    transport = httpx.Client(transport=httpx.MockTransport(respond))

    def create(**kwargs):
        return OpenAI(**kwargs, max_retries=0, http_client=transport)

    with patch.object(openai_adapter, "OpenAI", side_effect=create):
        result = llm._generate_response(
            "test",
            app_config={
                "llm_provider": "hopbase",
                "hopbase_api_key": "synthetic-hopbase-key",
            },
        )
    assert transport.is_closed
    if error:
        assert result.startswith("Error:")
        assert error in result
    else:
        assert result == content


@pytest.mark.parametrize("lang", ["en", "zh"])
def test_hopbase_settings_help(lang):
    path = ROOT / "webui" / "i18n" / f"{lang}.json"
    locale = json.loads(path.read_text(encoding="utf-8"))
    assert locale["Translation"]["llm_provider_label.hopbase"] == "HopBase"
    tips = get_llm_provider_tips("hopbase", locales={lang: locale}, ui_language=lang)
    assert "https://hop-base.com" in tips
    assert "https://api.hop-base.com/v1" in tips
    assert "gpt-5.4-mini" in tips
    assert "https://api.hop-base.com/api/v1/models/pricing" in tips
    assert "GET https://api.hop-base.com/v1/models" in tips
    assert "Chat Completions" in tips
    assert "404 model_not_found" in tips
    assert ("group" if lang == "en" else "分组") in tips
    assert ("same key" if lang == "en" else "同一个 Key") in tips
