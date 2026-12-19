"""Offline regression checks for the Xindu (星渡) OpenAI-compatible gateway provider."""

import json
import os
from pathlib import Path
from unittest.mock import patch

import httpx
import pytest
from openai import OpenAI

from app.config import config
from app.models.llm_provider import LLM_PROVIDER_CATEGORIES, get_llm_provider
from app.providers.llm.adapters import openai as openai_adapter
from app.services import llm
from webui.settings.llm import get_llm_provider_tips


ROOT_DIR = Path(__file__).parent.parent.parent
I18N_DIR = ROOT_DIR / "webui" / "i18n"


def test_xindu_registry_metadata():
    provider = get_llm_provider("xindu")
    assert provider is not None
    assert provider.provider_id == "xindu"
    assert provider.default_label == "Xindu"
    assert provider.adapter == "openai_compatible"
    assert provider.requires_api_key is True
    assert provider.default_base_url == "https://xindu.xyz/v1"
    assert provider.default_model == "gpt-5.4-mini"
    assert provider.api_key_url == "https://xindu.xyz"
    assert provider.model_docs_url == "https://xindu.xyz/docs"
    assert LLM_PROVIDER_CATEGORIES["xindu"] == "gateway"


@pytest.mark.parametrize(
    "base_url,model,expected_url,expected_model",
    [
        ("", "", "https://xindu.xyz/v1/chat/completions", "gpt-5.4-mini"),
        ("   ", "   ", "https://xindu.xyz/v1/chat/completions", "gpt-5.4-mini"),
        (
            "https://custom-relay.example/v1/",
            "deepseek-v3.2",
            "https://custom-relay.example/v1/chat/completions",
            "deepseek-v3.2",
        ),
    ],
)
def test_xindu_defaults_and_group_overrides(
    base_url, model, expected_url, expected_model
):
    snapshot = dict(config.app)
    requests_seen = []

    def respond(request: httpx.Request) -> httpx.Response:
        requests_seen.append(request)
        assert str(request.url) == expected_url
        assert request.headers["Authorization"] == "Bearer synthetic-xindu-key"
        assert json.loads(request.content) == {
            "model": expected_model,
            "messages": [{"role": "user", "content": "生成短视频脚本"}],
        }
        return httpx.Response(
            200,
            json={
                "id": "chatcmpl-xindu",
                "object": "chat.completion",
                "created": 0,
                "model": expected_model,
                "choices": [
                    {
                        "index": 0,
                        "message": {
                            "role": "assistant",
                            "content": "第一段文案。\n\n第二段文案。",
                        },
                        "finish_reason": "stop",
                    }
                ],
            },
        )

    transport = httpx.Client(transport=httpx.MockTransport(respond))

    def create(**kwargs):
        return OpenAI(**kwargs, max_retries=0, http_client=transport)

    with patch.object(openai_adapter, "OpenAI", side_effect=create) as factory:
        result = llm._generate_response(
            "生成短视频脚本",
            app_config={
                "llm_provider": "xindu",
                "xindu_api_key": "synthetic-xindu-key",
                "xindu_base_url": base_url,
                "xindu_model_name": model,
            },
        )
        factory.assert_called_once_with(
            api_key="synthetic-xindu-key",
            base_url=base_url.strip() or "https://xindu.xyz/v1",
        )

    assert result == "第一段文案。\n\n第二段文案。"
    assert len(requests_seen) == 1
    assert transport.is_closed
    assert config.app == snapshot


def test_xindu_missing_key_fails_locally_without_falling_back_to_openai_key():
    with (
        patch.dict(os.environ, {"OPENAI_API_KEY": "unrelated-env-key"}),
        patch.object(openai_adapter, "OpenAI") as factory,
    ):
        result = llm._generate_response(
            "test",
            app_config={
                "llm_provider": "xindu",
                "openai_api_key": "unrelated-config-key",
            },
        )

    assert result.startswith("Error:")
    assert "xindu: api_key is not set" in result
    factory.assert_not_called()


@pytest.mark.parametrize("status", [401, 403, 429, 500])
def test_xindu_http_errors_redact_credentials_and_close_transport(status):
    secret = "synthetic-xindu-secret"

    def respond(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            status,
            json={
                "error": {
                    "message": f"upstream rejected key {secret}",
                    "type": "api_error",
                }
            },
        )

    transport = httpx.Client(transport=httpx.MockTransport(respond))

    def create(**kwargs):
        return OpenAI(**kwargs, max_retries=0, http_client=transport)

    with patch.object(openai_adapter, "OpenAI", side_effect=create):
        result = llm._generate_response(
            "test",
            app_config={
                "llm_provider": "xindu",
                "xindu_api_key": secret,
            },
        )

    assert result.startswith("Error:")
    assert str(status) in result
    assert secret not in result
    assert transport.is_closed


def test_xindu_i18n_labels_and_tips_render_cleanly():
    locales = {
        lang: json.loads((I18N_DIR / f"{lang}.json").read_text(encoding="utf-8"))
        for lang in ("en", "zh")
    }
    assert locales["en"]["Translation"]["llm_provider_label.xindu"] == "Xindu"
    assert locales["zh"]["Translation"]["llm_provider_label.xindu"] == "星渡 (Xindu)"

    for lang in ("en", "zh"):
        tips = get_llm_provider_tips("xindu", locales=locales, ui_language=lang)
        assert "https://xindu.xyz" in tips
        assert "https://xindu.xyz/v1" in tips
        assert "https://xindu.xyz/docs" in tips
        assert "gpt-5.4-mini" in tips


def test_xindu_webui_settings_defaults_overrides_and_connection_test():
    from streamlit.testing.v1 import AppTest

    def widget_by_key(elements, key):
        return next(
            item
            for item in elements
            if str(getattr(item, "key", "")) == key
            or str(getattr(item, "key", "")).startswith(f"{key}_")
        )

    app_config = dict(
        config.app,
        llm_provider="xindu",
        xindu_api_key="",
        xindu_base_url="",
        xindu_model_name="",
    )
    with (
        patch.object(config, "app", app_config),
        patch.object(config, "ui", dict(config.ui, language="zh")),
        patch.object(config, "try_save_config", return_value=True),
        patch.object(
            llm, "test_connection", return_value=(True, "", 0.12)
        ) as test_connection,
    ):
        app = AppTest.from_file(str(ROOT_DIR / "webui" / "Main.py"), default_timeout=60)
        app.session_state["ui_language"] = "zh"
        app.session_state["settings_dialog_open"] = True
        app.session_state["settings_dialog_target_tab"] = "llm"
        app.run()

        assert not app.exception
        assert app.session_state["settings_llm_browse"] == "xindu"
        assert app.button(key="provider_manager_llm_item_xindu")
        assert (
            widget_by_key(app.text_input, "xindu_base_url_custom_input").value
            == "https://xindu.xyz/v1"
        )
        assert (
            widget_by_key(app.text_input, "xindu_model_name_input").value
            == "gpt-5.4-mini"
        )
        assert app_config["xindu_base_url"] == ""
        assert app_config["xindu_model_name"] == ""
        assert any("星渡 (Xindu)" in str(item.value) for item in app.markdown)

        widget_by_key(app.text_input, "xindu_api_key_input").set_value(
            "synthetic-ui-key"
        ).run()
        widget_by_key(app.text_input, "xindu_model_name_input").set_value(
            "claude-sonnet-4-6"
        ).run()
        assert app_config["xindu_api_key"] == "synthetic-ui-key"
        assert app_config["xindu_model_name"] == "claude-sonnet-4-6"

        widget_by_key(app.button, "test_llm_connection_button").click().run()
        test_connection.assert_called_once()
        tested = test_connection.call_args.kwargs["app_config"]
        assert tested["llm_provider"] == "xindu"
        assert tested["xindu_model_name"] == "claude-sonnet-4-6"
        assert not app.exception
