"""使用真实 OpenAI SDK 和离线传输验证 88API 的请求与响应。"""

import json
from unittest.mock import patch

import httpx
import pytest
from openai import OpenAI

from app.providers.llm.adapters import openai as openai_adapter
from app.services import llm


@pytest.mark.parametrize(
    "api_key,content,finish_reason,error",
    [
        ("test-key", "视频文案", "stop", None),
        ("  test-key  ", "视频文案", "stop", None),
        ("test-key", "", "stop", "empty text content"),
        ("test-key", "未完成的文案", "length", "output token limit"),
    ],
)
def test_88api_chat_completions(api_key, content, finish_reason, error):
    requests = []

    def respond(request):
        requests.append(request)
        return httpx.Response(
            200,
            json={
                "id": "test",
                "object": "chat.completion",
                "created": 0,
                "model": "deepseek-v4-flash",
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
    with patch.object(
        openai_adapter,
        "OpenAI",
        side_effect=lambda **kwargs: OpenAI(http_client=transport, **kwargs),
    ):
        result = llm._generate_response(
            "生成文案",
            app_config={"llm_provider": "88api", "88api_api_key": api_key},
        )

    assert transport.is_closed
    (request,) = requests
    assert request.method == "POST"
    assert str(request.url) == "https://api.88api.net/v1/chat/completions"
    assert request.headers["Authorization"] == "Bearer test-key"
    assert json.loads(request.content) == {
        "model": "deepseek-v4-flash",
        "messages": [{"role": "user", "content": "生成文案"}],
    }
    if error:
        assert result.startswith("Error:") and error in result
        assert "test-key" not in result
    else:
        assert result == content


@pytest.mark.parametrize("settings", [{}, {"88api_api_key": "   "}])
def test_88api_requires_its_own_key(settings):
    with patch.object(openai_adapter, "OpenAI") as client:
        result = llm._generate_response(
            "生成文案",
            app_config={
                "llm_provider": "88api",
                "openai_api_key": "unrelated-key",
                **settings,
            },
        )
    assert "88api: api_key is not set" in result
    client.assert_not_called()
