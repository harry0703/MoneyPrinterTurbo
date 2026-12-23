"""Offline contract checks for the explicitly registered LLM definitions."""

from importlib import import_module
from pkgutil import iter_modules

from app.models.llm_provider import (
    DEFAULT_LLM_PROVIDER_ID,
    LLM_PROVIDER_REGISTRY,
    LLM_PROVIDER_CATEGORIES,
    LLM_PROVIDERS,
    get_llm_provider,
)
from app.providers.llm import definitions
from app.providers.llm.spec import LLMProviderSpec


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


def test_lookup_preserves_case_insensitive_ids_without_unknown_fallback():
    assert get_llm_provider("BROCODING") is LLM_PROVIDERS["brocoding"]
    assert get_llm_provider("missing-provider") is None


def test_selector_covers_every_registered_provider_in_registry_order():
    from webui.settings.provider_manager import llm_selector_sections

    ids = [provider.provider_id for provider in LLM_PROVIDER_REGISTRY]
    assert set(LLM_PROVIDER_CATEGORIES) == set(ids)
    groups = llm_selector_sections(ids)
    expected = [
        ("Provider Official", "official"),
        ("Provider Account", "account"),
        ("Provider Gateway", "gateway"),
        ("Provider Local", "local"),
    ]
    assert groups == [
        (label, [provider for provider in ids if LLM_PROVIDER_CATEGORIES[provider] == category])
        for label, category in expected
    ]
    assert len([provider for _, providers in groups for provider in providers]) == len(ids)
    official = dict(groups)["Provider Official"]
    assert official[official.index("gemini") + 1] == "shengsuanyun"
