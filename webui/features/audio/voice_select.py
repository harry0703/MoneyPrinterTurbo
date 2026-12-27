"""Adapt provider metadata to the integrated picker and native fallback."""
from collections import Counter
import os

import streamlit as st

from app.providers.tts.voices import VoiceOption
from webui.components.voice_select import voice_selectbox
from webui.features.audio.voice_metadata import (
    prioritize_voices,
    voice_display_labels,
    voice_group,
    voice_group_label,
)


def _normalize_minimax_id(value):
    value = value.strip()
    identity = value.removeprefix("minimax:")
    return f"minimax:{identity}" if identity.strip() else ""


def _picker_data(options, selected, provider, translate):
    group_type, all_groups = (
        ("locale", "Voice All Languages") if any(option.locale for option in options)
        else ("model", "Voice All Models") if any(option.model for option in options)
        else ("kind", "Voice All Types")
    )
    collisions = Counter(
        (item.label, voice_group(item), item.gender, item.detail) for item in options
    )
    model_groups = {item.model for item in options if item.model}
    model_names = Counter(model.rsplit("/", 1)[-1] for model in model_groups)
    items = []
    for option in options:
        group = voice_group(option)
        group_label = voice_group_label(group, translate, group_type=group_type) if group else ""
        if group_type == "model" and group:
            short_name = group.rsplit("/", 1)[-1]
            if model_names[short_name] == 1:
                group_label = short_name
        gender_label = translate(option.gender) if option.gender else ""
        detail = option.detail
        if collisions[(option.label, group, option.gender, detail)] > 1:
            detail = " · ".join(filter(None, (detail, option.value)))
        items.append({
            "value": option.value, "label": option.label,
            "group": group, "groupLabel": group_label,
            "gender": option.gender, "genderLabel": gender_label,
            "detail": detail,
            "summary": " · ".join(filter(None, (group_label, gender_label, detail))),
        })
    return {
        "label": translate("Voice Picker Label"), "help": translate("Voice Picker Help"),
        "value": selected, "options": items, "allowCustom": provider == "minimax-tts",
        "text": {
            "search": translate("Voice Search"),
            "allGroups": translate(all_groups),
            "allGenders": translate("Voice All Genders"),
            "empty": translate("Voice No Matches"),
            "count": translate("Voice Matching Count"),
            "reset": translate("Voice Reset Filters"),
            "native": translate("Voice Native Picker"),
            "custom": translate("Voice Custom ID"),
            "useCustom": translate("Voice Use Custom ID"),
        },
    }


def render_voice_select(options, provider, saved_voice, *, script_language,
                        ui_language, translate, stable_selectbox, localized_key):
    ordered = prioritize_voices(options, script_language, ui_language)
    key = f"speech_synthesis_select_{provider}"
    session_key = localized_key(key)
    ids = {option.value for option in ordered}
    default = saved_voice if isinstance(saved_voice, str) and saved_voice in ids else ordered[0].value
    if provider == "minimax-tts" and isinstance(saved_voice, str) and saved_voice.startswith("minimax:"):
        default = _normalize_minimax_id(saved_voice) or default
    selected = st.session_state.get(session_key, default)
    if not isinstance(selected, str) or selected not in ids:
        if provider == "minimax-tts" and isinstance(selected, str):
            selected = _normalize_minimax_id(selected) or default
        else:
            selected = default
    if selected not in ids:
        # Only the explicit MiniMax policy above can produce a custom ID.
        ordered = [VoiceOption(selected, selected.removeprefix("minimax:")), *ordered]
    st.session_state[session_key] = selected

    forced_native = os.environ.get("MPT_NATIVE_VOICE_SELECT") == "1"
    native = forced_native or st.session_state.get("voice_picker_native", False)
    if not native:
        try:
            value, fallback = voice_selectbox(
                _picker_data(ordered, selected, provider, translate), session_key,
                normalize_custom=_normalize_minimax_id if provider == "minimax-tts" else None,
            )
        except OSError:
            # Missing or unreadable packaged assets are recoverable. Do not
            # catch arbitrary component/logic errors and silently mask bugs.
            st.warning(translate("Voice Picker Assets Unavailable"))
            native = True
            st.session_state["voice_picker_native"] = True
        else:
            if fallback:
                st.session_state["voice_picker_native"] = True
                st.rerun()
            if value != selected:
                st.session_state[session_key] = value
                st.rerun()
            return selected

    if native:
        labels = voice_display_labels(ordered, translate)
        value = stable_selectbox(
            translate("Voice Picker Label"), [option.value for option in ordered], selected,
            key=key, format_func=lambda value: labels.get(value, str(value)),
            help=translate("Voice Picker Help"), accept_new_options=provider == "minimax-tts",
        )
        if not forced_native and st.button(
            translate("Voice Enhanced Picker"), key=localized_key("voice_picker_enhanced"),
            type="tertiary",
        ):
            st.session_state["voice_picker_native"] = False
            st.rerun()
        return value

    return selected
