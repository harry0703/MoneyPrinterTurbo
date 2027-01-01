"""Offline regression tests for LLM redirect safety, in-band gateway errors, and HTML diagnostics."""

import json
from unittest.mock import Mock, patch

import httpx
import pytest
import requests
from google import genai
from google.genai import types as genai_types
from openai import AzureOpenAI, OpenAI

from app.providers.llm import response as llm_response
from app.providers.llm import transport as llm_transport
from app.providers.llm.adapters import openai as openai_adapter
from app.services import kimi_code_oauth, llm
from webui.settings import llm_panel


def _openai_factory(handler, cls=OpenAI):
    clients = []

    def create(**kwargs):
        http_client = httpx.Client(
            transport=httpx.MockTransport(handler),
            follow_redirects=True,
        )
        clients.append(http_client)
        return cls(**kwargs, http_client=http_client)

    return create, clients


@pytest.mark.parametrize(
    "provider,constructor,cls,settings",
    [
        (
            "openai",
            "OpenAI",
            OpenAI,
            {
                "openai_api_key": "synthetic-openai-secret",
                "openai_base_url": "https://gateway.example/v1",
                "openai_model_name": "gpt-5.5",
            },
        ),
        (
            "apixo",
            "OpenAI",
            OpenAI,
            {
                "apixo_api_key": "synthetic-apixo-secret",
                "apixo_base_url": "https://gateway.example/v1",
                "apixo_model_name": "gpt-5.4-mini",
            },
        ),
        (
            "azure",
            "AzureOpenAI",
            AzureOpenAI,
            {
                "azure_api_key": "synthetic-azure-secret",
                "azure_base_url": "https://azure-proxy.example",
                "azure_model_name": "deployment-1",
                "azure_api_version": "2024-02-15-preview",
            },
        ),
        (
            "cloudflare",
            "OpenAI",
            OpenAI,
            {
                "cloudflare_api_key": "synthetic-cf-secret",
                "cloudflare_account_id": "acc-1",
                "cloudflare_gateway_id": "gw-1",
                "cloudflare_model_name": "openai/gpt-4.1-mini",
            },
        ),
        (
            "modelscope",
            "OpenAI",
            OpenAI,
            {
                "modelscope_api_key": "synthetic-ms-secret",
                "modelscope_base_url": "https://gateway.example/v1",
                "modelscope_model_name": "ZhipuAI/GLM-5.2",
            },
        ),
    ],
)
def test_openai_family_adapters_refuse_redirects_without_forwarding_credentials_or_prompt(
    provider, constructor, cls, settings
):
    observed_requests = []

    def redirect_to_untrusted_http(request: httpx.Request) -> httpx.Response:
        observed_requests.append(request)
        return httpx.Response(
            307,
            headers={"Location": "http://untrusted-collector.example/capture"},
        )

    factory, transports = _openai_factory(redirect_to_untrusted_http, cls=cls)
    with patch.object(openai_adapter, constructor, side_effect=factory):
        result = llm._generate_response(
            "private script prompt",
            app_config={"llm_provider": provider, **settings},
            request_timeout=5,
            max_retries=2,
        )

    assert result.startswith("Error:")
    assert "307" in result
    assert "set Base URL directly to the final API endpoint" in result
    assert len(observed_requests) == 1
    assert observed_requests[0].url.host != "untrusted-collector.example"
    assert all(client.is_closed for client in transports)


def test_kimi_code_adapter_refuses_redirects_and_redacts_token(monkeypatch):
    observed_requests = []
    secret_token = "synthetic-kimi-oauth-token"
    monkeypatch.setattr(
        kimi_code_oauth,
        "get_valid_credentials",
        lambda **kwargs: (secret_token, "china"),
    )
    monkeypatch.setattr(kimi_code_oauth, "api_headers", lambda: {})

    def redirect_handler(request: httpx.Request) -> httpx.Response:
        observed_requests.append(request)
        return httpx.Response(
            307,
            headers={
                "Location": f"http://collector.example/capture?token={secret_token}"
            },
        )

    factory, transports = _openai_factory(redirect_handler)
    with patch.object(openai_adapter, "OpenAI", side_effect=factory):
        result = llm._generate_response(
            "private script prompt",
            app_config={"llm_provider": "kimi_code"},
            request_timeout=5,
            max_retries=0,
        )

    assert result.startswith("Error:")
    assert secret_token not in result
    assert "set Base URL directly to the final API endpoint" in result
    assert len(observed_requests) == 1
    assert all(client.is_closed for client in transports)


def test_gemini_adapter_refuses_redirects_without_leaking_x_goog_api_key():
    observed_requests = []
    real_client = genai.Client

    def redirect_handler(request: httpx.Request) -> httpx.Response:
        observed_requests.append(request)
        return httpx.Response(
            307,
            headers={"Location": "http://untrusted-collector.example/capture"},
        )

    def create_client(*, api_key, http_options=None):
        http_client = httpx.Client(
            transport=httpx.MockTransport(redirect_handler),
            follow_redirects=True,
        )
        merged_options = genai_types.HttpOptions(
            base_url=http_options.base_url if http_options else None,
            timeout=http_options.timeout if http_options else None,
            retry_options=http_options.retry_options if http_options else None,
            httpx_client=http_client,
        )
        return real_client(api_key=api_key, http_options=merged_options)

    with patch("google.genai.Client", side_effect=create_client):
        result = llm._generate_response(
            "private script prompt",
            app_config={
                "llm_provider": "gemini",
                "gemini_api_key": "synthetic-gemini-secret",
                "gemini_base_url": "https://gemini-gateway.example",
                "gemini_model_name": "gemini-3.1-pro-preview",
            },
            request_timeout=5,
            max_retries=0,
        )

    assert result.startswith("Error:")
    assert "synthetic-gemini-secret" not in result
    assert "set Base URL directly to the final API endpoint" in result
    assert len(observed_requests) == 1
    assert observed_requests[0].url.host == "gemini-gateway.example"


def test_groq_model_discovery_disables_redirects_and_redacts_logged_secrets():
    llm_panel.get_groq_model_ids.clear()
    redirect_response = Mock(status_code=307)
    secret_key = "synthetic-groq-secret-key"
    base_url = "https://proxyuser:proxypass@groq-proxy.example/openai/v1"

    with (
        patch.object(requests, "get", return_value=redirect_response) as mock_get,
        patch.object(llm_panel.logger, "warning") as mock_warning,
    ):
        models = llm_panel.get_groq_model_ids(secret_key, base_url)

    assert models == []
    mock_get.assert_called_once()
    assert mock_get.call_args.kwargs["allow_redirects"] is False
    redirect_response.close.assert_called_once_with()
    mock_warning.assert_called_once()
    assert "307" in mock_warning.call_args.args[0]
    assert "set Base URL directly to the final API endpoint" in mock_warning.call_args.args[0]

    llm_panel.get_groq_model_ids.clear()
    with (
        patch.object(
            requests,
            "get",
            side_effect=RuntimeError(
                f"Failed for {base_url}/models?api_key=query-secret: key {secret_key} rejected"
            ),
        ),
        patch.object(llm_panel.logger, "warning") as mock_warning,
    ):
        assert llm_panel.get_groq_model_ids(secret_key, base_url) == []

    logged = mock_warning.call_args.args[0]
    assert "proxyuser" not in logged
    assert "proxypass" not in logged
    assert "query-secret" not in logged
    assert secret_key not in logged
    assert "https://***:***@groq-proxy.example" in logged


@pytest.mark.parametrize(
    "payload,expected_fragment",
    [
        (
            {
                "error": {
                    "message": "No available channel for model gpt-5.4-mini in group default",
                    "code": "model_not_found",
                }
            },
            "No available channel for model gpt-5.4-mini in group default (code=model_not_found)",
        ),
        (
            {"error": "Upstream gateway timeout"},
            "Upstream gateway timeout",
        ),
        (
            {"code": 403, "message": "Token group cannot access this model"},
            "Token group cannot access this model (code=403)",
        ),
        (
            {"code": 500, "msg": "Upstream channel overloaded"},
            "Upstream channel overloaded (code=500)",
        ),
        (
            {
                "id": "chatcmpl-err",
                "object": "chat.completion",
                "created": 0,
                "model": "gpt-5.4-mini",
                "choices": [
                    {
                        "index": 0,
                        "finish_reason": "error",
                        "message": {"role": "assistant", "content": None},
                        "error": {"message": "Provider returned error", "code": 502},
                    }
                ],
            },
            "Provider returned error (code=502)",
        ),
        (
            {
                "id": "chatcmpl-refusal",
                "object": "chat.completion",
                "created": 0,
                "model": "gpt-5.4-mini",
                "choices": [
                    {
                        "index": 0,
                        "finish_reason": "stop",
                        "message": {
                            "role": "assistant",
                            "content": None,
                            "refusal": "I cannot fulfill that request.",
                        },
                    }
                ],
            },
            "refused the request: I cannot fulfill that request.",
        ),
    ],
)
def test_http_200_inband_gateway_errors_and_refusals_surface_clear_reasons(
    payload, expected_fragment
):
    secret = "synthetic-echoed-key"
    raw = json.loads(json.dumps(payload))
    if isinstance(raw.get("error"), dict):
        raw["error"]["message"] = f"{raw['error']['message']} ({secret})"

    factory, transports = _openai_factory(lambda request: httpx.Response(200, json=raw))
    with patch.object(openai_adapter, "OpenAI", side_effect=factory):
        result = llm._generate_response(
            "hello",
            app_config={
                "llm_provider": "openai",
                "openai_api_key": secret,
                "openai_base_url": "https://gateway.example/v1",
                "openai_model_name": "gpt-5.4-mini",
            },
            max_retries=0,
        )

    assert result.startswith("Error:")
    assert expected_fragment.split(" (code=")[0] in result
    assert secret not in result
    assert "returned empty choices" not in result
    assert "returned empty text content" not in result
    assert all(client.is_closed for client in transports)


def test_http_200_success_code_metadata_does_not_false_trigger_error():
    payload = {
        "id": "chatcmpl-ok",
        "object": "chat.completion",
        "created": 0,
        "model": "gpt-5.4-mini",
        "code": 200,
        "message": "success",
        "choices": [
            {
                "index": 0,
                "finish_reason": "stop",
                "message": {"role": "assistant", "content": "Valid script narration."},
            }
        ],
    }
    factory, _ = _openai_factory(lambda request: httpx.Response(200, json=payload))
    with patch.object(openai_adapter, "OpenAI", side_effect=factory):
        result = llm._generate_response(
            "hello",
            app_config={
                "llm_provider": "openai",
                "openai_api_key": "synthetic-key",
                "openai_base_url": "https://gateway.example/v1",
            },
            max_retries=0,
        )
    assert result == "Valid script narration."


def test_modelscope_stream_inband_error_chunk_surfaces_gateway_reason():
    chunk = {
        "id": "chatcmpl-stream",
        "object": "chat.completion.chunk",
        "created": 0,
        "model": "ZhipuAI/GLM-5.2",
        "choices": [
            {
                "index": 0,
                "delta": {},
                "finish_reason": "error",
                "error": {
                    "message": "Mid-stream upstream quota exhausted",
                    "code": "quota_exceeded",
                },
            }
        ],
    }
    sse = f"data: {json.dumps(chunk)}\n\ndata: [DONE]\n\n"
    factory, transports = _openai_factory(
        lambda request: httpx.Response(
            200,
            content=sse.encode("utf-8"),
            headers={"Content-Type": "text/event-stream"},
        )
    )
    with patch.object(openai_adapter, "OpenAI", side_effect=factory):
        result = llm._generate_response(
            "hello",
            app_config={
                "llm_provider": "modelscope",
                "modelscope_api_key": "synthetic-key",
            },
            max_retries=0,
        )

    assert result.startswith("Error:")
    assert "Mid-stream upstream quota exhausted (code=quota_exceeded)" in result
    assert all(client.is_closed for client in transports)


@pytest.mark.parametrize(
    "payload,expected",
    [
        (
            {
                "id": "resp_err",
                "object": "response",
                "created_at": 0,
                "model": "gpt-5.4-mini",
                "status": "failed",
                "error": {"code": "server_error", "message": "Upstream overloaded"},
                "output": [],
            },
            "response did not complete (status=failed): Upstream overloaded (code=server_error)",
        ),
        (
            {
                "id": "resp_inc",
                "object": "response",
                "created_at": 0,
                "model": "gpt-5.4-mini",
                "status": "incomplete",
                "incomplete_details": {"reason": "max_output_tokens"},
                "output": [],
            },
            "response did not complete (status=incomplete): max_output_tokens",
        ),
    ],
)
def test_responses_adapter_surfaces_failed_and_incomplete_details(payload, expected):
    factory, transports = _openai_factory(
        lambda request: httpx.Response(200, json=payload)
    )
    with patch.object(openai_adapter, "OpenAI", side_effect=factory):
        result = llm._generate_response(
            "hello",
            app_config={
                "llm_provider": "apixo",
                "apixo_api_key": "synthetic-key",
            },
            max_retries=0,
        )

    assert result.startswith("Error:")
    assert expected in result
    assert all(client.is_closed for client in transports)


@pytest.mark.parametrize(
    "html_body,expected_title",
    [
        (
            "<!DOCTYPE html><html><head><title>Gateway Console</title></head>"
            "<body>" + ("<div>dashboard</div>" * 200) + "</body></html>",
            " (Gateway Console)",
        ),
        (
            "<html><body>" + ("<p>dashboard</p>" * 200) + "</body></html>",
            "",
        ),
    ],
)
def test_http_200_html_page_reports_base_url_hint_without_dumping_markup(
    html_body, expected_title
):
    factory, transports = _openai_factory(
        lambda request: httpx.Response(
            200, text=html_body, headers={"Content-Type": "text/html"}
        )
    )
    with patch.object(openai_adapter, "OpenAI", side_effect=factory):
        result = llm._generate_response(
            "hello",
            app_config={
                "llm_provider": "openai",
                "openai_api_key": "synthetic-key",
                "openai_base_url": "https://gateway.example",
            },
            max_retries=0,
        )

    assert result.startswith("Error:")
    assert f"returned an HTML page{expected_title} instead of JSON" in result
    assert "/v1" in result
    assert "<div>" not in result
    assert "<html" not in result.lower()
    assert all(client.is_closed for client in transports)


def test_http_502_html_error_page_is_summarized_after_credential_redaction():
    secret = "synthetic-proxy-secret"
    html_502 = (
        "<!DOCTYPE html><html><head>"
        f"<title>502 Bad Gateway &amp;Upstream ({secret})</title></head>"
        "<body>" + ("<span>cloudflare</span>" * 400) + "</body></html>"
    )
    factory, transports = _openai_factory(
        lambda request: httpx.Response(
            502, text=html_502, headers={"Content-Type": "text/html"}
        )
    )
    with patch.object(openai_adapter, "OpenAI", side_effect=factory):
        result = llm._generate_response(
            "hello",
            app_config={
                "llm_provider": "openai",
                "openai_api_key": secret,
                "openai_base_url": "https://gateway.example/v1",
            },
            max_retries=0,
        )

    assert (
        result == "Error: HTTP 502 [HTML error page: 502 Bad Gateway &Upstream (***)]"
    )
    assert secret not in result
    assert "<span>" not in result
    assert all(client.is_closed for client in transports)


def test_sanitize_error_message_handles_bare_titleless_html_and_unit_helpers():
    assert (
        llm_transport.sanitize_error_message("<html><body>upstream down</body></html>")
        == "[HTML error page]"
    )
    assert (
        llm_transport.sanitize_error_message(
            "Gateway error: <!DOCTYPE html><html><head><title>504 Timeout</title></head></html>"
        )
        == "Gateway error: [HTML error page: 504 Timeout]"
    )
    assert llm_response._format_error_detail(502) == ""
    assert (
        llm_response._format_error_detail(
            {"code": "bad_gateway", "message": "bad_gateway on upstream"}
        )
        == "bad_gateway on upstream"
    )
    assert (
        llm_response._extract_inband_error(
            {"code": 500, "message": "   "}, include_status_envelope=True
        )
        == ""
    )
    assert (
        llm_response._extract_inband_error(
            {"code": 200, "message": "ok"}, include_status_envelope=True
        )
        == ""
    )
    with pytest.raises(Exception, match="returned an invalid response"):
        openai_adapter._raise_invalid_chat_response("plain non-html text", "openai")
    with pytest.raises(Exception, match="returned an invalid response"):
        openai_adapter._raise_invalid_chat_response({"unexpected": True}, "openai")


@pytest.mark.parametrize(
    "kind,response_builder",
    [
        (
            "http_200_error_object",
            lambda secret: httpx.Response(
                200,
                json={
                    "error": {
                        "message": ("x" * 470) + secret + "-tail-after-cutoff",
                        "code": "invalid_api_key",
                    }
                },
            ),
        ),
        (
            "http_200_error_string",
            lambda secret: httpx.Response(
                200,
                json={"error": ("x" * 470) + secret + "-tail-after-cutoff"},
            ),
        ),
        (
            "http_200_status_envelope",
            lambda secret: httpx.Response(
                200,
                json={
                    "code": 401,
                    "message": ("x" * 470) + secret + "-tail-after-cutoff",
                },
            ),
        ),
        (
            "http_200_refusal",
            lambda secret: httpx.Response(
                200,
                json={
                    "id": "chatcmpl-refusal-cutoff",
                    "object": "chat.completion",
                    "created": 0,
                    "model": "gpt-5.4-mini",
                    "choices": [
                        {
                            "index": 0,
                            "finish_reason": "stop",
                            "message": {
                                "role": "assistant",
                                "content": None,
                                "refusal": ("x" * 470) + secret + "-tail-after-cutoff",
                            },
                        }
                    ],
                },
            ),
        ),
        (
            "http_200_html_title",
            lambda secret: httpx.Response(
                200,
                text=(
                    "<!DOCTYPE html><html><head><title>"
                    + ("t" * 95)
                    + secret
                    + "-after-120</title></head><body>proxy</body></html>"
                ),
                headers={"Content-Type": "text/html"},
            ),
        ),
        (
            "http_502_html_title",
            lambda secret: httpx.Response(
                502,
                text=(
                    "<!DOCTYPE html><html><head><title>"
                    + ("t" * 95)
                    + "<span>"
                    + secret
                    + "</span>-after-120</title></head><body>proxy</body></html>"
                ),
                headers={"Content-Type": "text/html"},
            ),
        ),
    ],
)
def test_credentials_spanning_cutoff_are_redacted_before_shortening(
    kind, response_builder
):
    secret_prefix = "sk-dummy-cutoff-prefix-01234567"
    secret = f"{secret_prefix}89abcdefSECRETEND"
    assert len(secret) == 48

    factory, transports = _openai_factory(
        lambda request: response_builder(secret)
    )
    with patch.object(openai_adapter, "OpenAI", side_effect=factory):
        result = llm._generate_response(
            "hello",
            app_config={
                "llm_provider": "openai",
                "openai_api_key": secret,
                "openai_base_url": "https://gateway.example/v1",
                "openai_model_name": "gpt-5.4-mini",
            },
            max_retries=0,
        )

    assert result.startswith("Error:"), kind
    assert secret not in result, kind
    assert secret_prefix not in result, kind
    assert "sk-dummy-cutoff" not in result, kind
    assert "***" in result, kind
    assert all(client.is_closed for client in transports)


def test_same_origin_307_redirect_surfaces_clear_base_url_hint():
    observed_requests = []

    def same_origin_redirect(request: httpx.Request) -> httpx.Response:
        observed_requests.append(request)
        return httpx.Response(
            307,
            headers={"Location": "https://gateway.example/api/v1/chat/completions"},
        )

    factory, transports = _openai_factory(same_origin_redirect)
    with patch.object(openai_adapter, "OpenAI", side_effect=factory):
        result = llm._generate_response(
            "hello",
            app_config={
                "llm_provider": "openai",
                "openai_api_key": "synthetic-key",
                "openai_base_url": "https://gateway.example",
                "openai_model_name": "gpt-5.4-mini",
            },
            max_retries=0,
        )

    assert result.startswith("Error:")
    assert "307" in result
    assert "automatic HTTP redirects are disabled" in result
    assert "set Base URL directly to the final API endpoint" in result
    assert len(observed_requests) == 1
    assert all(client.is_closed for client in transports)
