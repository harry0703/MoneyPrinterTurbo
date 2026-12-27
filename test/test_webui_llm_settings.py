"""Regression checks for LLM settings without external requests."""

import pytest
from streamlit.testing.v1 import AppTest

from app.models.llm_provider import get_llm_provider
from webui.settings import llm


def _endpoint_app(ui_language, configured_base_url, has_api_key, malformed_base_url):
    import streamlit as st

    from app.models.llm_provider import get_llm_provider
    from webui.settings.llm import render_service_endpoint_selector

    st.session_state["ui_language"] = ui_language
    endpoint = render_service_endpoint_selector(
        get_llm_provider("moonshot"),
        configured_base_url=configured_base_url,
        malformed_base_url=malformed_base_url,
        has_api_key=has_api_key,
        tr=str,
        tr_optional=lambda *args, **kwargs: "",
    )
    st.text(endpoint.base_url if endpoint else "custom")


@pytest.mark.parametrize(
    ("language", "base_url", "has_key", "malformed", "expected"),
    [
        ("en", "", False, False, "global"),
        ("zh", "", False, False, "china"),
        ("en", "", True, False, "china"),
        ("en", "", False, True, "custom"),
        ("en", "https://example.invalid/v1", False, False, "custom"),
    ],
)
def test_endpoint_selector_preserves_legacy_and_malformed_defaults(
    language, base_url, has_key, malformed, expected
):
    app = AppTest.from_function(
        _endpoint_app, args=(language, base_url, has_key, malformed)
    ).run()
    assert not app.exception
    assert (
        app.selectbox(key=f"moonshot_service_endpoint_select_{language}").value
        == expected
    )


def test_endpoint_selector_only_persists_known_regions(monkeypatch):
    writes = []
    monkeypatch.setattr(llm, "_set_runtime_config", lambda *args: writes.append(args))
    provider = get_llm_provider("moonshot")
    global_endpoint = next(
        item for item in provider.service_endpoints if item.endpoint_id == "global"
    )
    app = AppTest.from_function(_endpoint_app, args=("zh", "", False, False)).run()
    selector = "moonshot_service_endpoint_select_zh"
    assert writes == []
    app.selectbox(key=selector).select("global").run()
    assert not app.exception
    assert app.text[0].value == global_endpoint.base_url
    assert writes == [
        ("app", provider.config_key("base_url"), global_endpoint.base_url)
    ]
    app.selectbox(key=selector).select("custom").run()
    assert not app.exception
    assert app.text[0].value == "custom"
    assert len(writes) == 1


def test_tips_fall_back_to_english_for_other_languages():
    provider = get_llm_provider("moonshot")
    locales = {
        "en": {"Translation": {provider.tips_key: "English {default_base_url}"}},
        "ru": {"Translation": {provider.tips_key: "Unexpected Russian"}},
    }
    endpoint = provider.preferred_service_endpoint(prefer_international=True)
    assert llm.get_llm_provider_tips("moonshot", locales=locales, ui_language="ru") == (
        f"English {endpoint.base_url}"
    )


def test_connection_error_uses_translated_regional_hint_and_keeps_original():
    provider = get_llm_provider("moonshot")
    error = "401: unauthorized"

    def optional(key, *, fallback_language):
        assert key == provider.authentication_error_key
        assert fallback_language == "en"
        return "Check {base_url}: {error}"

    assert (
        llm.format_llm_connection_error(
            "moonshot",
            "https://example.invalid/v1",
            error,
            tr=str,
            tr_optional=optional,
        )
        == f"Check https://example.invalid/v1: {error}"
    )
    assert (
        llm.format_llm_connection_error(
            "moonshot", "", "Timeout", tr=str, tr_optional=optional
        )
        == "Timeout"
    )
