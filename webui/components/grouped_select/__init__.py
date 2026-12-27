"""Reusable native grouped single-select with optional status text."""

from pathlib import Path

import streamlit as st

_ASSET_DIR = Path(__file__).parent
_HTML = (_ASSET_DIR / "select.html").read_text(encoding="utf-8")
_CSS = (_ASSET_DIR / "select.css").read_text(encoding="utf-8")
_JS = (_ASSET_DIR / "select.js").read_text(encoding="utf-8")


def normalize_groups(groups, format_func=str, option_statuses=None, option_descriptions=None):
    """Serialize groups in input order; accept only unique, nonempty string IDs."""
    normalized = []
    values = set()
    for group_label, options in groups:
        items = []
        for value in options:
            if not isinstance(value, str) or not value:
                raise ValueError("Grouped select values must be nonempty strings")
            if value in values:
                raise ValueError("Grouped select values must be unique")
            values.add(value)
            item = {
                "value": value,
                "label": str(format_func(value)),
                "status": str((option_statuses or {}).get(value, "")),
            }
            if option_descriptions is not None:
                item["description"] = str(option_descriptions.get(value) or "")
            items.append(item)
        if items:
            normalized.append({"label": str(group_label), "options": items})
    if not values:
        raise ValueError("Grouped select options cannot be empty")
    return normalized


def grouped_selectbox(
    label,
    groups,
    default_value,
    key,
    format_func=str,
    settings_label="",
    on_settings=None,
    selection_notes=None,
    option_statuses=None,
    option_descriptions=None,
    disabled=False,
):
    """Return a stable string ID; callers supply the fully scoped session key.

    The component owns DOM rendering and Streamlit event synchronization.
    Callers own translation, option order, and the meaning of status texts.
    """
    normalized = normalize_groups(groups, format_func, option_statuses, option_descriptions)
    valid_values = [item["value"] for group in normalized for item in group["options"]]
    if default_value not in valid_values:
        default_value = valid_values[0]
    selected_value = st.session_state.get(key, default_value)
    if selected_value not in valid_values:
        selected_value = default_value
    st.session_state[key] = selected_value
    component_key = f"{key}_component"

    def apply_selection():
        event = st.session_state.get(component_key, {}).get("selected")
        if not disabled and event in valid_values:
            st.session_state[key] = event

    # Declare within the render lifecycle (as for other Components v2).
    component = st.components.v2.component(
        # The first-run tour targets the real settings button. Its CSS is
        # namespaced, so it can be mounted in the document without a shadow root.
        "mpt_grouped_select", html=_HTML, css=_CSS, js=_JS, isolate_styles=False,
    )
    component(
        key=component_key,
        data={
            "label": label,
            "settingsLabel": settings_label,
            "controlId": f"{key}_control",
            "value": selected_value,
            "selectionNote": (selection_notes or {}).get(selected_value, ""),
            "groups": normalized,
            "showDescriptions": option_descriptions is not None,
            "disabled": bool(disabled),
        },
        # Streamlit 先执行所有控件回调，再重绘页面。组件渲染时触发 rerun
        # 会中断当前轮次，丢掉同一批次中其他控件的选择事件。
        on_selected_change=apply_selection,
        on_settings_change=on_settings or (lambda: None),
    )
    return selected_value
