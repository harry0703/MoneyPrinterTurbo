"""Qwen models that DashScope serves only from its multimodal endpoint.

qwen4-max, qwen3.8-max, qwen3.7-plus and other multimodal models are refused by
the text endpoint with "url error, please check url!", even for a text prompt.
The requests go through the real DashScope SDK; only the HTTP transport is
replaced.
"""

import json

import pytest
import requests

from app.services import llm

TEXT_ENDPOINT = "/services/aigc/text-generation/generation"
MULTIMODAL_ENDPOINT = "/services/aigc/multimodal-generation/generation"
URL_ERROR = {
    "code": "InvalidParameter",
    "message": "url error, please check url！",
    "request_id": "request-test",
}


def _choice(content, finish_reason="stop"):
    return {
        "output": {
            "choices": [
                {
                    "finish_reason": finish_reason,
                    "message": {"role": "assistant", "content": content},
                }
            ]
        },
        "usage": {"input_tokens": 1, "output_tokens": 1},
        "request_id": "request-test",
    }


@pytest.fixture
def dashscope_http(monkeypatch):
    """Answer each DashScope endpoint with its own (status, body) and log calls."""
    answers, calls = {}, []

    def post(_session, url, *, json, headers, timeout, **_kwargs):
        endpoint = "/services/" + url.split("/services/", 1)[1]
        calls.append((endpoint, json, headers["Authorization"], timeout))
        status, body = answers[endpoint]
        return _http_response(status, body)

    monkeypatch.setattr(requests.Session, "post", post)
    return answers, calls


def _http_response(status, body):
    response = requests.Response()
    response.status_code = status
    response.headers["Content-Type"] = "application/json"
    response._content = json.dumps(body, ensure_ascii=False).encode("utf-8")
    return response


def _settings(model_name):
    return {
        "llm_provider": "qwen",
        "qwen_api_key": "test-key",
        "qwen_model_name": model_name,
    }


def test_multimodal_model_is_called_on_the_multimodal_endpoint(dashscope_http):
    answers, calls = dashscope_http
    answers[TEXT_ENDPOINT] = (400, URL_ERROR)
    answers[MULTIMODAL_ENDPOINT] = (200, _choice([{"text": "你好\n"}, {"text": "世界"}]))

    answer = llm._generate_response("Say hello", app_config=_settings("qwen4-max"))

    assert answer == "你好\n世界"
    assert [call[0] for call in calls] == [TEXT_ENDPOINT, MULTIMODAL_ENDPOINT]
    _, body, authorization, _ = calls[1]
    assert body["model"] == "qwen4-max"
    assert body["input"]["messages"] == [
        {"role": "user", "content": [{"text": "Say hello"}]}
    ]
    assert body["parameters"] == {"result_format": "message"}
    assert authorization == "Bearer test-key"


def test_connection_test_accepts_a_multimodal_model(dashscope_http):
    answers, calls = dashscope_http
    answers[TEXT_ENDPOINT] = (400, URL_ERROR)
    answers[MULTIMODAL_ENDPOINT] = (200, _choice([{"text": "OK"}]))

    ok, error, _ = llm.test_connection(app_config=_settings("qwen3.7-plus"))

    assert ok, error
    assert [call[3] for call in calls] == [llm.LLM_CONNECTION_TEST_TIMEOUT_SECONDS] * 2


def test_cut_off_multimodal_answer_is_refused(dashscope_http):
    answers, _ = dashscope_http
    answers[TEXT_ENDPOINT] = (400, URL_ERROR)
    answers[MULTIMODAL_ENDPOINT] = (200, _choice([{"text": "Half a"}], "length"))

    answer = llm._generate_response("Say hello", app_config=_settings("qwen4-max"))

    assert answer.startswith("Error:")
    assert "output token limit" in answer


def test_multimodal_endpoint_error_is_reported(dashscope_http):
    answers, _ = dashscope_http
    answers[TEXT_ENDPOINT] = (400, URL_ERROR)
    answers[MULTIMODAL_ENDPOINT] = (
        403,
        {"code": "AccessDenied", "message": "Access denied.", "request_id": "r"},
    )

    answer = llm._generate_response("Say hello", app_config=_settings("qwen4-max"))

    assert answer.startswith("Error:")
    assert "AccessDenied" in answer


@pytest.mark.parametrize(
    "status, body, expected",
    [
        (200, _choice("Hello"), "Hello"),
        (
            400,
            {"code": "InvalidParameter", "message": "Range of input length", "request_id": "r"},
            "Range of input length",
        ),
        (
            401,
            {"code": "InvalidApiKey", "message": "Invalid API-key", "request_id": "r"},
            "Invalid API-key",
        ),
    ],
    ids=["text-model", "other-parameter-error", "bad-key"],
)
def test_only_the_url_error_uses_the_multimodal_endpoint(
    dashscope_http, status, body, expected
):
    answers, calls = dashscope_http
    answers[TEXT_ENDPOINT] = (status, body)

    answer = llm._generate_response("Say hello", app_config=_settings("qwen-max"))

    assert expected in answer
    assert [call[0] for call in calls] == [TEXT_ENDPOINT]
