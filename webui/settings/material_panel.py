"""Settings tab for choosing and configuring material providers."""

import streamlit as st

from app.config import config
from app.providers.material.registry import VIDEO_SOURCE_GROUPS
from webui.core.widgets import localized_widget_key
from webui.settings.material import render_material_guide
from webui.settings.material_video import render_material_provider_settings
from webui.settings.navigation import (
    activate_settings_provider, current_material_provider_labels, initialize_material_navigation,
    material_provider_readiness, on_provider_filter_change, select_material_for_settings,
)
from webui.settings.provider_panel import (
    provider_manager_columns, render_provider_activation, render_provider_heading, render_provider_manager_list,
)


def render_material_settings(right_config_panel, app_settings, *, tr, tr_optional):
    with right_config_panel:
        if right_config_panel.open:
            if "settings_material_group" not in st.session_state:
                initialize_material_navigation("material", app_settings)
            sections = {
                "ai_video": ("AI Video", "AI Video Generation APIs Help"),
                "ai_image": ("AI Image", "AI Image Generation APIs Help"),
                "stock_video": ("Stock Video", "Stock Video APIs Help"),
            }
            group_key = localized_widget_key("provider_manager_material_group")
            if st.session_state.get(group_key) not in sections:
                previous_group = st.session_state.get("settings_material_group")
                st.session_state[group_key] = (
                    previous_group if previous_group in sections else "stock_video"
                )
            group_labels = {group: tr(keys[0]) for group, keys in sections.items()}
            group = st.segmented_control(
                tr("Material API Tab"),
                list(sections),
                format_func=group_labels.__getitem__,
                key=group_key,
                selection_mode="single",
                required=True,
                label_visibility="collapsed",
                width="content",
            )
            if group not in sections:
                group = "stock_video"
            st.session_state["settings_material_group"] = group
            providers = VIDEO_SOURCE_GROUPS[group]
            remembered = dict(st.session_state.get("settings_material_providers", {}))
            active_source = app_settings.get("video_source", "pexels")
            provider = remembered.get(group)
            if provider not in providers:
                provider = active_source if active_source in providers else providers[0]
            remembered[group] = provider
            st.session_state["settings_material_providers"] = remembered
            labels = current_material_provider_labels(tr_optional=tr_optional)
            provider_list, material_form_panel, material_guide_panel = (
                provider_manager_columns("material")
            )
            material_heading = material_form_panel.container(gap=None)
            with material_form_panel:
                render_material_provider_settings(provider, tr=tr)
            current_settings = config.snapshot_config_with_pending(config.app)
            configured_material = material_provider_readiness(current_settings).get(group, ())
            status_overrides = {"wikimedia": tr("TTS No Key Required")}
            with provider_list:
                render_provider_manager_list(
                    group, providers, labels,
                    configured_material,
                    active_source, provider,
                    lambda item: select_material_for_settings(group, item),
                    tr=tr, on_filter_change=on_provider_filter_change,
                    status_overrides=status_overrides,
                )
            render_provider_heading(
                material_heading, labels[provider], provider, active_source,
                configured_material, tr=tr, status_override=status_overrides.get(provider),
            )
            render_material_guide(
                material_guide_panel, provider, tr(sections[group][1]),
                tr=tr,
            )
            render_provider_activation(
                material_form_panel, group, provider, active_source,
                tr=tr, on_activate=activate_settings_provider,
            )
