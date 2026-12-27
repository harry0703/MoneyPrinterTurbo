"""Presentation-only provider discovery helpers.

Stable IDs remain owned by the existing registries. Unknown/new LLM providers
remain discoverable without requiring a second registry entry.
"""

from app.models.llm_provider import FEATURED_LLM_GATEWAY_IDS, LLM_PROVIDER_CATEGORIES


_LLM_SECTION_LABELS = {
    "official": "Provider Official",
    "account": "Provider Account",
    "gateway": "Provider Gateway",
    "local": "Provider Local",
}


def provider_sections(
    providers, labels, configured, active, query="", *,
    configured_only=False, llm_groups=False, explicit_groups=None,
):
    """Filter and group IDs, preserving registry order and avoiding duplicates."""
    configured = set(configured)
    query = query.strip().casefold()
    sections = {}
    if explicit_groups is not None:
        # Use caller-provided domain categories, not LLM-specific rules.
        filtered = {
            provider for provider in providers
            if (not configured_only or provider in configured)
            and (not query or query in f"{labels.get(provider, provider)} {provider}".casefold())
        }
        return [(group, [provider for provider in ids if provider in filtered])
                for group, ids in explicit_groups if any(provider in filtered for provider in ids)]
    for provider in dict.fromkeys(providers):
        if configured_only and provider not in configured:
            continue
        if query and query not in (
            f"{labels.get(provider, provider)} {provider}".casefold()
        ):
            continue
        if not llm_groups:
            section = None
        elif provider in configured:
            section = "Provider Configured"
        elif provider in FEATURED_LLM_GATEWAY_IDS:
            section = _LLM_SECTION_LABELS["official"]
        else:
            section = _LLM_SECTION_LABELS[LLM_PROVIDER_CATEGORIES.get(provider, "gateway")]
        sections.setdefault(section, []).append(provider)
    if not llm_groups:
        # Material categories already define the scope. Preserve the registry's
        # sponsor/product order even when active or configured status changes.
        return [(None, sections[None])] if None in sections else []
    order = (
        "Provider Configured", "Provider Official", "Provider Account",
        "Provider Gateway", "Provider Local",
    )
    # 仅在已配置分组内置顶使用中的服务，未填密钥时保持与主下拉框相同的顺序。
    if "Provider Configured" in sections:
        sections["Provider Configured"].sort(key=lambda item: item != active)
    result = [(section, sections[section]) for section in order if section in sections]
    if configured_only:
        ids = [provider for _, providers in result for provider in providers]
        return [(None, ids)] if ids else []
    return result


def llm_selector_sections(providers):
    """Stable categories for the main selector; configuration never reorders it."""
    return provider_sections(
        providers, {}, (), None, llm_groups=True,
    )


def provider_option_statuses(providers, configured, configured_label, unconfigured_label, *, optional=()):
    """Keep display status independent of the underlying provider ID."""
    configured, optional = set(configured), set(optional)
    return (
        {provider: configured_label for provider in providers if provider in configured},
        {provider: unconfigured_label for provider in providers
         if provider not in configured and provider not in optional},
    )


def include_unavailable_provider(groups, labels, notes, saved_provider, translate):
    """保留未知服务的选择，等待用户明确选择已注册的服务。"""
    if saved_provider not in labels:
        warning = translate("Provider Unavailable")
        groups.append((warning, (saved_provider,)))
        labels[saved_provider] = saved_provider
        notes[saved_provider] = warning


def select_visible_provider(sections, selected):
    """Keep the selection if visible or if there are no results."""
    visible = [provider for _, providers in sections for provider in providers]
    return selected if not visible or selected in visible else visible[0]


def provider_guide_body(message):
    """Drop only the redundant plain first-level template title.

    The surrounding guide supplies a heading. Preserve the remaining Markdown,
    including all links, sponsorship text, and any subsequent headings.
    """
    first, separator, rest = message.partition("\n")
    if (
        separator
        and first.startswith("##### ")
        and first[6:].strip()
        and not any(char in first for char in "[]<>`")
    ):
        return rest
    return message


def credential_field_label(original, generic):
    """Shorten known credential labels without changing referral markup.

    Unknown markup is retained to avoid losing a link or credential qualifier.
    """
    for marker in (" ([", "（["):
        prefix, found, suffix = original.partition(marker)
        if found and "](" in suffix and not any(c in prefix for c in "[]()（）"):
            return generic + found + suffix
    if any(char in original for char in "[]()（）"):
        return original
    return generic


def material_source_statuses(groups, readiness, configured_label, unconfigured_label):
    """Return separate option statuses and selected-source notes.

    Local files require no credentials. The selector owns presentation and
    never needs to know how a provider's configuration is determined.
    """
    configured = {provider for ids in readiness.values() for provider in ids}
    statuses = {}
    notes = {}
    for group, providers in groups.items():
        if group == "local":
            continue
        for provider in providers:
            if provider in configured:
                statuses[provider] = configured_label
            else:
                notes[provider] = unconfigured_label
    return statuses, notes
