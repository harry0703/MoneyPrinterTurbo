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
        ("modelflare", 403, {"code": "insufficient_user_quota"}),
        ("modelgo", 402, {"code": 402, "metadata": {"error_class": "billing_insufficient"}}),
    ],
)
def test_script_stops_after_provider_rejects_request_for_insufficient_balance(
    provider, status, provider_error
):
    requests = []

    def reject_billing(request):
        requests.append(request)
        return httpx.Response(
            status, json={"error": {"message": "Insufficient balance", **provider_error}}
        )

    def create_client(**options):
        transport = httpx.MockTransport(reject_billing)
        return OpenAI(**options, http_client=httpx.Client(transport=transport))

    with patch.object(openai_adapter, "OpenAI", side_effect=create_client):
        script = llm.generate_script(
            "Coffee", app_config={"llm_provider": provider, f"{provider}_api_key": "test-key"}
        )

    assert script == ""
    assert len(requests) == 1
    assert (requests[0].method, requests[0].url.path) == ("POST", "/v1/chat/completions")
