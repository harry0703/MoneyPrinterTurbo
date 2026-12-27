"""Shared Streamlit presentation for LLM, material and TTS settings panels."""

import streamlit as st

from webui.core.widgets import localized_widget_key
from webui.settings.provider_manager import provider_sections


def render_provider_manager_list(
    scope, providers, labels, configured, active, selected, on_select, *,
    tr, on_filter_change, llm_groups=False, status_overrides=None, explicit_groups=None,
):
    search = st.text_input(
        tr("Provider Search"),
        placeholder=tr("Provider Search"),
        label_visibility="collapsed",
        key=f"provider_manager_{scope}_search",
        type="search",
        live="200ms",
    )
    filters = ("all", "configured")
    # Capture display labels in the render context. Streamlit may serialize
    # button-group values outside that context (including AppTest).
    filter_labels = {"all": tr("Provider All"), "configured": tr("Provider Configured")}
    filter_key = localized_widget_key(f"provider_manager_{scope}_filter")
    filter_value = st.segmented_control(
        tr("Provider Filter"),
        filters,
        default="all",
        format_func=filter_labels.__getitem__,
        key=filter_key,
        on_change=on_filter_change,
        args=(scope, filter_key, providers, labels, selected, on_select, llm_groups, explicit_groups),
        selection_mode="single",
        required=True,
        label_visibility="collapsed",
        width="content",
    )
    sections = provider_sections(
        providers, labels, configured, active, search,
        configured_only=filter_value == "configured", llm_groups=llm_groups,
        explicit_groups=explicit_groups,
    )
    with st.container(
        height="content", border=False, gap=None, key=f"provider_manager_{scope}_list"
    ):
        if not sections:
            st.caption(tr("Provider No Results"))
        for section, ids in sections:
            section_key = section.replace(" ", "_").lower() if section else "flat"
            with st.container(
                key=f"provider_manager_{scope}_section_{section_key}", gap=None,
            ):
                if section:
                    st.caption(tr(section))
                for provider in ids:
                    status, icon = None, None
                    if provider == active:
                        status, icon = tr("Provider In Use"), ":material/check:"
                        if provider not in configured:
                            detail = (status_overrides or {}).get(provider)
                            status += f" · {detail or tr('Provider Configure First')}"
                    elif provider in configured:
                        status, icon = tr("Provider Configured"), ":material/check_circle:"
                    elif provider in (status_overrides or {}):
                        status = status_overrides[provider]
                    st.button(
                        labels[provider],
                        key=f"provider_manager_{scope}_item_{provider}",
                        # Secondary is reserved for the selected row. Tertiary
                        # remains borderless even if a browser ignores the CSS.
                        type="secondary" if provider == selected else "tertiary",
                        icon=icon,
                        icon_position="right",
                        help=status,
                        width="stretch",
                        wrap=True,
                        on_click=on_select,
                        args=(provider,),
                    )

def provider_manager_columns(scope):
    """Three panels with a scoped responsive layout; no frontend dependency."""
    with st.container(key=f"provider_manager_layout_{scope}", gap="small"):
        return st.columns([0.85, 1.15, 1.2], gap="medium")

def render_provider_heading(
    panel, label, provider, active, configured, *, tr, status_override=None
):
    # Local readiness is not a remote connection test. In-use and configured
    # are independent, including when a default provider has no credentials yet.
    status = []
    if provider == active:
        status.append(f":material/check: {tr('Provider In Use')}")
    if provider not in configured:
        status.append(status_override or tr("Provider Configure First"))
    elif provider != active:
        status.append(f":material/check_circle: {tr('Provider Configured')}")
    with panel.container(
        horizontal=True, horizontal_alignment="distribute",
        vertical_alignment="center", gap="small",
        key="provider_manager_heading",
    ):
        st.markdown(f"**{label}**", width="content")
        if status:
            st.caption(" · ".join(status), width="content")

def render_provider_guide(panel, *messages, tr):
    with panel.container(key="provider_manager_guide", gap="small"):
        with st.container(key="provider_manager_guide_title", gap=None):
            st.markdown(f"**{tr('Provider Setup Guide')}**")
        for message in messages:
            if message:
                st.markdown(message)

def render_provider_activation(panel, section, provider, active, *, tr, on_activate):
    if provider != active:
        panel.button(
            tr("Provider Make Active"),
            key=f"provider_manager_activate_{section}_{provider}",
            type="primary",
            width="content",
            on_click=on_activate,
            args=(section, provider),
        )
    if st.session_state.pop("settings_provider_activation_error", False):
        panel.warning(tr("Provider Configuration Changed"))
