"""Offline contract checks for the explicitly registered LLM definitions."""

from importlib import import_module
from pkgutil import iter_modules
from unittest.mock import patch

import pytest

from app.models.llm_provider import (
    DEFAULT_LLM_PROVIDER_ID,
    LLM_PROVIDER_REGISTRY,
    LLM_PROVIDER_CATEGORIES,
    LLM_PROVIDERS,
    get_llm_provider,
)
from app.providers.llm import definitions
from app.providers.llm.adapters import openai as openai_adapter
from app.providers.llm.spec import LLMProviderSpec
from app.services import llm


def test_every_definition_is_registered_once():
    modules = {
        entry.name: import_module(f"{definitions.__name__}.{entry.name}")
        for entry in iter_modules(definitions.__path__)
    }
    assert set(modules) == set(LLM_PROVIDERS)
    assert len(LLM_PROVIDER_REGISTRY) == len(modules)
    for name, module in modules.items():
        assert isinstance(module.PROVIDER, LLMProviderSpec)
        assert module.PROVIDER.provider_id == name
        assert get_llm_provider(name) is module.PROVIDER
    assert DEFAULT_LLM_PROVIDER_ID in modules


def test_anubis_router_is_a_configurable_openai_compatible_gateway():
    provider = get_llm_provider("anubis_router")

    assert provider is not None
    assert LLM_PROVIDER_CATEGORIES[provider.provider_id] == "gateway"
    assert provider.default_label == "Anubis Router"
    assert provider.adapter == "openai_compatible"
    assert provider.default_base_url == "https://api.anubisrouter.com/v1"
    assert provider.api_key_url == "https://anubisrouter.com/console/keys"
    assert provider.requires_api_key
    assert provider.requires_base_url
    assert provider.default_model == ""
    assert provider.requires_model_name


def test_anubis_router_dispatches_with_configured_model_and_endpoint():
    with patch.object(openai_adapter, "generate", return_value="mocked answer") as generate:
        result = llm._generate_response(
            "fixture prompt",
            app_config={
                "llm_provider": "anubis_router",
                "anubis_router_api_key": "fixture-key",
                "anubis_router_model_name": "vendor/fixture-model",
            },
        )

    assert result == "mocked answer"
    generate.assert_called_once()
    arguments = generate.call_args.kwargs
    assert arguments["adapter"] == "openai_compatible"
    assert arguments["api_key"] == "fixture-key"
    assert arguments["base_url"] == "https://api.anubisrouter.com/v1"
    assert arguments["model_name"] == "vendor/fixture-model"


@pytest.mark.parametrize(
    ("settings", "expected_error"),
    [
        ({"anubis_router_model_name": "fixture/model"}, "api_key is not set"),
        ({"anubis_router_api_key": "fixture-key"}, "model_name is not set"),
    ],
)
def test_anubis_router_requires_key_and_explicit_model(settings, expected_error):
    settings = {"llm_provider": "anubis_router", **settings}
    with patch.object(openai_adapter, "generate") as generate:
        result = llm._generate_response("fixture prompt", app_config=settings)

    assert expected_error in result
    generate.assert_not_called()


def test_anubis_router_dispatch_propagates_adapter_error_safely():
    with patch.object(openai_adapter, "generate", side_effect=RuntimeError("mock failure")):
        result = llm._generate_response(
            "fixture prompt",
            app_config={
                "llm_provider": "anubis_router",
                "anubis_router_api_key": "fixture-key",
                "anubis_router_model_name": "vendor/fixture-model",
            },
        )

    assert result.startswith("Error:")
    assert "mock failure" in result
    assert "fixture-key" not in result


def test_anubis_router_dispatch_reports_empty_adapter_response():
    with patch.object(
        openai_adapter,
        "generate",
        side_effect=ValueError("[anubis_router] returned an empty response"),
    ):
        result = llm._generate_response(
            "fixture prompt",
            app_config={
                "llm_provider": "anubis_router",
                "anubis_router_api_key": "fixture-key",
                "anubis_router_model_name": "vendor/fixture-model",
            },
        )

    assert result.startswith("Error:")
    assert "empty response" in result
    assert "fixture-key" not in result


def test_lookup_preserves_case_insensitive_ids_without_unknown_fallback():
    assert get_llm_provider("BROCODING") is LLM_PROVIDERS["brocoding"]
    assert get_llm_provider("missing-provider") is None


def test_selector_covers_every_registered_provider_in_registry_order():
    from webui.settings.provider_manager import llm_selector_sections

    ids = [provider.provider_id for provider in LLM_PROVIDER_REGISTRY]
    assert set(LLM_PROVIDER_CATEGORIES) == set(ids)
    groups = llm_selector_sections(ids)
    featured_gateways = [
        "apimart", "modelgo", "modelflare", "jalapeno", "hiapi", "hotapi", "88api", "a6api",
    ]
    assert all(LLM_PROVIDER_CATEGORIES[key] == "gateway" for key in featured_gateways)
    display_groups = dict.fromkeys(featured_gateways, "official")
    categories = {**LLM_PROVIDER_CATEGORIES, **display_groups}
    expected = [
        ("Provider Official", "official"),
        ("Provider Account", "account"),
        ("Provider Gateway", "gateway"),
        ("Provider Local", "local"),
    ]
    assert groups == [
        (label, [provider for provider in ids if categories[provider] == category])
        for label, category in expected
    ]
    assert len([provider for _, providers in groups for provider in providers]) == len(ids)
    featured = dict(groups)["Provider Official"]
    start = featured.index("gemini") + 1
    expected_order = ["shengsuanyun", "volcengine", *featured_gateways]
    assert featured[start:start + len(expected_order)] == expected_order
