"""Voice picker translation, sorting, labels and local filtering."""

from collections import Counter


def voice_group(option):
    return option.locale or option.model or option.kind


def locale_label(locale, translate):
    key = f"Voice Locale {locale}"
    label = translate(key)
    return f"{label} ({locale})" if label != key else locale


def voice_group_label(group, translate, *, group_type="locale"):
    kinds = {
        "system": "Voice Type System",
        "voice_cloning": "Voice Type Cloning",
        "voice_generation": "Voice Type Generation",
    }
    if group_type == "kind":
        return translate(kinds[group]) if group in kinds else group
    if group_type == "model":
        return group
    return locale_label(group, translate)


def voice_display_labels(options, translate):
    """Searchable, unique native Selectbox labels, even with duplicate names.

    Streamlit serializes formatted labels, so collisions must not cause a
    different provider ID to be selected. Disambiguate only when necessary.
    """
    base = {}
    for option in options:
        details = []
        if option.locale:
            details.append(locale_label(option.locale, translate))
        if option.model:
            details.append(option.model.rsplit("/", 1)[-1])
        if option.gender:
            details.append(translate(option.gender))
        if option.detail:
            details.append(option.detail)
        if option.kind:
            details.append(voice_group_label(option.kind, translate, group_type="kind"))
        base[option.value] = " · ".join([option.label, *details])
    counts = Counter(base.values())
    # Reserve every unique label first. Allocate collision suffixes in stable
    # ID order, independently of catalog order or the preferred locale.
    result = {value: label for value, label in base.items() if counts[label] == 1}
    used = set(result.values())
    for value in sorted(base):
        label = base[value]
        if counts[label] == 1:
            continue
        candidate = f"{label} ({value})"
        unique = candidate
        suffix = 2
        while unique in used:
            unique = f"{candidate} [{suffix}]"
            suffix += 1
        used.add(unique)
        result[value] = unique
    return {value: result[value] for value in base}


def prioritize_voices(options, script_language, ui_language):
    """Prefer an exact script locale, then its base language, without filtering.

    When script detection is automatic, UI language is only an ordering hint.
    Provider catalogs without explicit locale metadata retain their order.
    """
    preferred = str(script_language or ui_language or "").replace("_", "-").casefold()
    if not preferred:
        return list(options)
    language = preferred.split("-", 1)[0]

    def rank(option):
        locale = option.locale.casefold()
        if locale == preferred:
            return 0
        if locale and locale.split("-", 1)[0] == language:
            return 1
        return 2

    return sorted(options, key=rank)


def visible_voice_options(options, group, gender, current):
    """Apply facets without silently selecting another voice.

    Keep the current catalog option visible even when excluded by a filter.
    A zero-match filter must not result in an empty selector or config write.
    """
    matched = [
        option for option in options
        if (not group or voice_group(option) == group)
        and (not gender or option.gender == gender)
    ]
    selected = next((option for option in options if option.value == current), None)
    outside = selected is not None and selected not in matched
    visible = [selected, *matched] if outside else matched
    return visible, len(matched), outside
