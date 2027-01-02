"""Check the gateway ID and the chat request without contacting Infron."""

import json
from unittest.mock import patch

import httpx
import pytest
from openai import OpenAI

from app.providers.llm.adapters import openai as openai_adapter
from app.services import llm


def test_infron_does_not_reuse_an_openai_key():
    with patch.object(openai_adapter, "OpenAI") as factory:
        result = llm._generate_response(
            "hello",
            app_config={"llm_provider": "infron", "openai_api_key": "other-key"},
        )
    assert "infron: api_key is not set" in result
    factory.assert_not_called()


@pytest.mark.parametrize(
    "overrides,endpoint,model",
    [
        (
            {"infron_base_url": "", "infron_model_name": ""},
            "https://llm.onerouter.pro/v1",
            "openai/gpt-4o-mini",
        ),
        (
            {
                "infron_base_url": "https://proxy.example/v1/",
                "infron_model_name": "openai/gpt-5-mini",
            },
            "https://proxy.example/v1",
            "openai/gpt-5-mini",
        ),
    ],
)
@pytest.mark.parametrize(
    "content,finish,expected",
    [
        ("Complete", "stop", "Complete"),
        ("", "stop", "returned empty text content"),
        ("Partial", "length", "finish_reason=length"),
        (None, "rejected-key", "401"),
    ],
)
def test_infron_chat(
    monkeypatch, overrides, endpoint, model, content, finish, expected
):
    requests = []

    def respond(request):
        requests.append(request)
        if finish == "rejected-key":
            return httpx.Response(
                401, json={"error": {"message": "Invalid key test-infron-key"}}
            )
        return httpx.Response(
            200,
            json={
                "id": "test",
                "object": "chat.completion",
                "model": model,
                "created": 0,
                "choices": [
                    {
                        "index": 0,
                        "message": {"role": "assistant", "content": content},
                        "finish_reason": finish,
                    }
                ],
            },
        )

    transport = httpx.Client(transport=httpx.MockTransport(respond))
    monkeypatch.setattr(
        openai_adapter, "OpenAI", lambda **kw: OpenAI(**kw, http_client=transport)
    )
    result = llm._generate_response(
        "hello",
        app_config={
            "llm_provider": "infron",
            "infron_api_key": "test-infron-key",
            **overrides,
        },
    )
    assert transport.is_closed
    assert len(requests) == 1
    request = requests[0]
    assert str(request.url) == f"{endpoint}/chat/completions"
    assert request.headers["Authorization"] == "Bearer test-infron-key"
    assert json.loads(request.content) == {
        "model": model,
        "messages": [{"role": "user", "content": "hello"}],
    }
    if content and finish == "stop":
        assert result == expected
    else:
        assert result.startswith("Error:")
        assert expected in result
        assert "test-infron-key" not in result
        assert "Partial" not in result
