from webui.settings.provider_manager import (
    credential_field_label,
    material_source_statuses,
    provider_guide_body,
    provider_sections,
    select_visible_provider,
)


def test_provider_sections_prioritize_configured_and_active_without_duplicates():
    providers = ["openai", "hiapi", "ollama", "openai_codex", "hiapi"]
    labels = {provider: provider for provider in providers}
    assert provider_sections(
        providers, labels, ("openai", "hiapi"), "hiapi", llm_groups=True
    ) == [
        ("Provider Configured", ["hiapi", "openai"]),
        ("Provider Account", ["openai_codex"]),
        ("Provider Local", ["ollama"]),
    ]


def test_provider_search_matches_label_and_id_with_configured_filter():
    labels = {"openai": "OpenAI", "moonshot": "Kimi", "new": "New"}
    assert provider_sections(
        labels, labels, ("moonshot",), "openai", "MOON", configured_only=True
    ) == [(None, ["moonshot"])]
    assert provider_sections(
        labels, labels, ("moonshot",), "openai", "openai", configured_only=True
    ) == []
    assert provider_sections(
        labels, labels, (), None, "new", llm_groups=True
    ) == [("Provider Gateway", ["new"])]


def test_search_and_filter_never_add_nonmatching_or_duplicate_providers():
    labels = {"hiapi": "HiAPI", "openai": "OpenAI", "unknown": "New provider"}
    assert provider_sections(
        ["hiapi", "openai", "hiapi", "unknown"], labels, ("hiapi",), "openai",
        " HIAPI ", llm_groups=True,
    ) == [("Provider Configured", ["hiapi"])]
    assert provider_sections(
        labels, labels, ("hiapi",), "openai", configured_only=True,
    ) == [(None, ["hiapi"])]


def test_guide_removes_only_redundant_plain_template_heading():
    body = (
        "- **API Key**: [Register](https://example.test/?ref=mpt)\n"
        "- **Model**: `model-name`\n\n"
        "##### Offer details\n"
        "Existing promotional terms."
    )
    assert provider_guide_body("##### Provider Configuration\n" + body) == body
    assert provider_guide_body("##### 服务商配置说明\n" + body) == body
    assert provider_guide_body(body) == body
    assert provider_guide_body("##### [Provider](https://example.test)\n" + body) == (
        "##### [Provider](https://example.test)\n" + body
    )
    assert provider_guide_body("##### Heading only") == "##### Heading only"


def test_material_list_stays_flat_in_registry_order():
    labels = {"first": "First", "second": "Second", "third": "Third"}
    assert provider_sections(labels, labels, ("third", "second"), "third") == [
        (None, ["first", "second", "third"])
    ]
    assert provider_sections(
        labels, labels, ("third", "second"), "third", configured_only=True
    ) == [(None, ["second", "third"])]


def test_configured_llm_filter_is_flat_and_active_first():
    labels = {"openai": "OpenAI", "hiapi": "HiAPI", "moonshot": "Kimi"}
    assert provider_sections(
        labels, labels, ("openai", "hiapi"), "hiapi",
        configured_only=True, llm_groups=True,
    ) == [(None, ["hiapi", "openai"])]


def test_explicit_filter_selection_keeps_visible_or_empty_selection():
    results = [(None, ["hiapi", "openai"])]
    assert select_visible_provider(results, "openai") == "openai"
    assert select_visible_provider(results, "moonshot") == "hiapi"
    assert select_visible_provider([], "moonshot") == "moonshot"


def test_credential_label_keeps_referral_markup_and_qualifiers():
    url = "https://metaso.cn/minimax-h3/?s=MPT"
    english = f"Metaso MiniMax API Key ([Get one]({url}))"
    chinese = f"秘塔 MiniMax API Key（[专属链接获取]({url})）"
    assert credential_field_label(english, "API Key") == f"API Key ([Get one]({url}))"
    assert credential_field_label(chinese, "API Key") == f"API Key（[专属链接获取]({url})）"
    assert credential_field_label("HiAPI Video API Key", "API Key") == "API Key"
    original = "Provider Token (optional)"
    assert credential_field_label(original, "API Token") == original
    other = f"[Provider setup]({url})"
    assert credential_field_label(other, "API Key") == other
    stock = f"Stock API Key ([Get key]({url})) :green[Free]"
    assert credential_field_label(stock, "API Key") == f"API Key ([Get key]({url})) :green[Free]"


def test_material_source_status_keeps_order_and_excludes_local_files():
    groups = {
        "stock_video": ("pexels", "pixabay"),
        "ai_image": ("useapi_image",),
        "local": ("local",),
    }
    statuses, notes = material_source_statuses(
        groups, {"stock_video": ("pexels",), "ai_image": (), "local": ("local",)},
        "Configured", "Not configured",
    )
    assert statuses == {"pexels": "Configured"}
    assert notes == {"pixabay": "Not configured", "useapi_image": "Not configured"}


def test_material_source_status_skips_configure_note_for_optional_sources():
    groups = {
        "stock_video": ("pexels", "pixabay", "wikimedia"),
        "local": ("local",),
    }
    statuses, notes = material_source_statuses(
        groups, {"stock_video": ("pexels",), "local": ()},
        "Configured", "Not configured", optional=("wikimedia",),
    )
    assert statuses == {"pexels": "Configured"}
    assert notes == {"pixabay": "Not configured"}
