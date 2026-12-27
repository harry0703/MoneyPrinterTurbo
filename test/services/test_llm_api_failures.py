import json
from types import SimpleNamespace
from unittest.mock import patch

import httpx
import pytest
from openai import OpenAI

from app.controllers.v1 import llm as controller
from app.models.exception import HttpException
from app.models.schema import VideoScriptRequest, VideoTermsRequest
from app.providers.llm.adapters import openai as openai_adapter
from app.services import llm


@pytest.mark.parametrize(
    "service,handler,body,failed",
    [
        (
            "generate_script",
            controller.generate_video_script,
            VideoScriptRequest(video_subject="Coffee"),
            "Error: quota exhausted",
        ),
        (
            "generate_script",
            controller.generate_video_script,
            VideoScriptRequest(video_subject="Coffee"),
            "",
        ),
        ("generate_terms", controller.generate_video_terms, VideoTermsRequest(), []),
    ],
)
def test_provider_failure_does_not_return_success(service, handler, body, failed):
    request = SimpleNamespace(headers={"x-task-id": "request-1"})
    with patch.object(controller.llm, service, return_value=failed):
        with pytest.raises(HttpException) as raised:
            handler(request, body)
    assert raised.value.status_code == 503
    assert "unavailable" in raised.value.message


@pytest.mark.parametrize(
    "provider, status, provider_error",
    [
        ("a6api", 401, {"code": "invalid_api_key"}),
        ("a6api", 403, {"code": "token_quota_exhausted"}),
        ("a6api", 403, {"code": "model_not_allowed"}),
        ("a6api", 403, {"code": "group_access_denied"}),
        ("a6api", 403, {"code": "access_denied"}),
        ("modelflare", 403, {"code": "insufficient_user_quota"}),
        (
            "modelgo",
            402,
            {"code": 402, "metadata": {"error_class": "billing_insufficient"}},
        ),
    ],
)
def test_script_stops_after_permanent_provider_rejection(
    provider, status, provider_error
):
    requests = []

    def reject_request(request):
        requests.append(request)
        return httpx.Response(
            status, json={"error": {"message": "Request rejected", **provider_error}}
        )

    def create_client(**options):
        transport = httpx.MockTransport(reject_request)
        return OpenAI(**options, http_client=httpx.Client(transport=transport))

    with patch.object(openai_adapter, "OpenAI", side_effect=create_client):
        script = llm.generate_script(
            "Coffee",
            app_config={"llm_provider": provider, f"{provider}_api_key": "test-key"},
        )

    assert script == ""
    assert len(requests) == 1
    assert (requests[0].method, requests[0].url.path) == (
        "POST",
        "/v1/chat/completions",
    )


def test_a6api_script_recovers_after_temporary_failure():
    requests = []

    def respond(request):
        requests.append(request)
        if len(requests) == 1:
            return httpx.Response(503, json={"error": {"message": "Unavailable"}})
        return httpx.Response(
            200,
            json={
                "id": "test",
                "object": "chat.completion",
                "created": 0,
                "model": "Vendor/Model-X",
                "choices": [
                    {
                        "index": 0,
                        "message": {"role": "assistant", "content": "咖啡飘香"},
                        "finish_reason": "stop",
                    }
                ],
            },
        )

    def create_client(**options):
        # 禁用 SDK 内部重试，单独验证文案生成层的重试策略。
        transport = httpx.MockTransport(respond)
        return OpenAI(
            **options, max_retries=0, http_client=httpx.Client(transport=transport)
        )

    with patch.object(openai_adapter, "OpenAI", side_effect=create_client):
        script = llm.generate_script(
            "Coffee",
            app_config={
                "llm_provider": "a6api",
                "a6api_api_key": "test-key",
                "a6api_model_name": "Vendor/Model-X",
            },
        )

    assert script == "咖啡飘香"
    assert len(requests) == 2
    for request in requests:
        assert str(request.url) == "https://a6api666.top/v1/chat/completions"
        assert request.headers["Authorization"] == "Bearer test-key"
        assert json.loads(request.content)["model"] == "Vendor/Model-X"
