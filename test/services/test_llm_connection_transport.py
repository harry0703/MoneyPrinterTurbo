"""Exercise connection-test limits at each provider's transport boundary."""

import json
import sys
from types import SimpleNamespace
from unittest.mock import Mock, patch

import pytest
import requests
from google import genai

from app.providers.llm.adapters import openai as openai_adapter
from app.providers.llm.adapters import claude_code
from app.services import llm


def test_qwen_connection_test_sets_dashscope_http_timeout(monkeypatch):
    post = Mock(side_effect=requests.Timeout("request timed out"))
    monkeypatch.setattr(requests.Session, "post", post)

    ok, error, _ = llm.test_connection(
        app_config={"llm_provider": "qwen", "qwen_api_key": "synthetic-key"}
    )

    assert not ok
    assert "timed out" in error.lower()
    post.assert_called_once()
    assert post.call_args.kwargs["timeout"] == llm.LLM_CONNECTION_TEST_TIMEOUT_SECONDS


def test_gemini_connection_test_converts_timeout_and_disables_retries(monkeypatch):
    options = []
    generate = Mock(return_value=SimpleNamespace(text="OK"))

    class FakeClient:
        def __init__(self, *, api_key, http_options):
            options.append(http_options)
            self.models = SimpleNamespace(generate_content=generate)

        def __enter__(self):
            return self

        def __exit__(self, *_):
            pass

    monkeypatch.setattr(genai, "Client", FakeClient)
    ok, _, _ = llm.test_connection(
        app_config={
            "llm_provider": "gemini",
            "gemini_api_key": "synthetic-key",
            "gemini_base_url": "https://gateway.example.invalid",
        }
    )

    assert ok
    generate.assert_called_once()
    (http_options,) = options
    assert http_options.base_url == "https://gateway.example.invalid"
    assert http_options.timeout == llm.LLM_CONNECTION_TEST_TIMEOUT_SECONDS * 1000
    assert http_options.retry_options.attempts == 1


def test_litellm_connection_test_does_not_use_sdk_default_retries():
    completion = Mock(
        return_value=SimpleNamespace(
            choices=[SimpleNamespace(message=SimpleNamespace(content="OK"))]
        )
    )
    with patch.dict(sys.modules, {"litellm": SimpleNamespace(completion=completion)}):
        ok, _, _ = llm.test_connection(
            app_config={
                "llm_provider": "litellm",
                "litellm_model_name": "openai/synthetic-model",
            }
        )

    assert ok
    completion.assert_called_once()
    assert completion.call_args.kwargs["timeout"] == llm.LLM_CONNECTION_TEST_TIMEOUT_SECONDS
    assert completion.call_args.kwargs["max_retries"] == 0


@pytest.mark.parametrize("configured_timeout", [5, 300])
def test_claude_connection_test_caps_but_never_extends_user_timeout(
    monkeypatch, configured_timeout
):
    monkeypatch.setattr(claude_code.shutil, "which", lambda _: "/synthetic/bin/claude")
    run = Mock(
        return_value=SimpleNamespace(
            stdout=json.dumps({"result": "OK", "is_error": False}),
            stderr="",
            returncode=0,
        )
    )
    monkeypatch.setattr(claude_code.subprocess, "run", run)
    ok, _, _ = llm.test_connection(
        app_config={
            "llm_provider": "claude_code",
            "claude_code_timeout": configured_timeout,
        }
    )

    assert ok
    run.assert_called_once()
    assert run.call_args.kwargs["timeout"] == min(
        configured_timeout, llm.LLM_CONNECTION_TEST_TIMEOUT_SECONDS
    )


def test_connection_test_does_not_reveal_key_echoed_by_gateway(monkeypatch):
    credential = "synthetic-gateway-credential-NOT-a-standard-token"
    create = Mock(side_effect=ValueError(f"Credential {credential} is invalid"))
    fake_client = SimpleNamespace(
        chat=SimpleNamespace(completions=SimpleNamespace(create=create))
    )
    monkeypatch.setattr(openai_adapter, "OpenAI", lambda **kwargs: fake_client)
    warning = Mock()
    monkeypatch.setattr(llm.logger, "warning", warning)

    ok, error, _ = llm.test_connection(
        app_config={
            "llm_provider": "openai",
            "openai_api_key": credential,
        }
    )

    assert not ok
    assert error == "Credential *** is invalid"
    warning.assert_called_once()
    assert credential not in warning.call_args.args[0]


@pytest.mark.parametrize("region", ["", "global"])
def test_kimi_connection_test_uses_issuing_region_and_masks_subscription_token(monkeypatch, region):
    from app.services import kimi_code_oauth

    # Include a shorter legacy configured value to ensure redaction matches the
    # whole token, rather than disclosing its suffix after a partial replacement.
    legacy_key = "synthetic-legacy-key"
    token = f"{legacy_key}-subscription-suffix"
    monkeypatch.setattr(kimi_code_oauth, "get_valid_credentials", lambda **kwargs: (token, region))
    # 在途调用读取凭证后，另一会话可能已经切换授权区域。请求仍要跟随原 token。
    monkeypatch.setattr(kimi_code_oauth, "authorized_region", lambda: "china")
    monkeypatch.setattr(kimi_code_oauth, "api_headers", lambda: {})
    create = Mock(side_effect=ValueError(f"Credential {token} is invalid"))
    fake_client = SimpleNamespace(
        chat=SimpleNamespace(completions=SimpleNamespace(create=create))
    )
    sdk = Mock(return_value=fake_client)
    monkeypatch.setattr(openai_adapter, "OpenAI", sdk)
    warning = Mock()
    monkeypatch.setattr(llm.logger, "warning", warning)

    ok, error, _ = llm.test_connection(
        app_config={
            "llm_provider": "kimi_code",
            "kimi_code_api_key": legacy_key,
            "kimi_code_base_url": "https://untrusted.example/v1",
        }
    )

    assert not ok
    assert error == "Credential *** is invalid"
    assert sdk.call_args.kwargs["base_url"] == kimi_code_oauth.api_base_url(region or "china")
    assert all("subscription-suffix" not in call.args[0] for call in warning.call_args_list)


@pytest.mark.parametrize(
    "field,value",
    [("api_key", 42), ("model_name", ["invalid"]), ("base_url", {"host": "invalid"})],
)
def test_invalid_config_field_is_rejected_before_transport(monkeypatch, field, value):
    from webui.settings.provider_readiness import configured_llm_providers

    sdk = Mock(side_effect=AssertionError("must not contact a provider"))
    monkeypatch.setattr(openai_adapter, "OpenAI", sdk)
    field_name = f"openai_{field}"
    settings = {
        "llm_provider": "openai",
        "openai_api_key": "synthetic-key",
        field_name: value,
    }

    assert "openai" not in configured_llm_providers(settings, {})
    ok, error, _ = llm.test_connection(app_config=settings)
    assert not ok
    assert error == f"openai: {field_name} must be a string"
    sdk.assert_not_called()
