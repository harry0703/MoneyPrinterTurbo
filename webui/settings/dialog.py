"""Compose Settings tabs without owning the application's dialog lifecycle."""

import streamlit as st

from app.config import config
from app.models.llm_provider import DEFAULT_LLM_PROVIDER_ID
from webui.core.settings import _save_runtime_config, _set_runtime_config
from webui.core.widgets import localized_widget_key
from webui.settings.llm_panel import render_llm_settings
from webui.settings.material_panel import render_material_settings
from webui.settings.navigation import (
    activate_settings_provider, initialize_material_navigation,
    on_provider_filter_change, remember_settings_tab,
)
from webui.settings.publish import (
    render_supabird_settings, render_upload_post_settings, render_vicevox_settings,
)
from webui.settings.system import render_cache_management_settings, render_interface_settings
from webui.settings.transfer import _render_key_backup_settings
from webui.settings.tts import render_tts_provider_manager


def render_settings_dialog(*, tr, tr_optional, locales, is_desktop):
    app_settings = config.snapshot_config_with_pending(config.app)
    ui_settings = config.snapshot_config_with_pending(config.ui)
    with st.container(key="settings_dialog_content"):
        # Driver.js puts its first-run overlay above Streamlit dialogs. When the
        # highlighted Settings button is clicked, dismiss the tour via its own
        # close handler so it releases pointer and keyboard focus normally.
        st.html(
            """<script>document.querySelector(".driver-popover-close-btn")?.click();</script>""",
            unsafe_allow_javascript=True,
        )
        # 历史 hide_config 只用于隐藏旧基础设置面板。改为固定设置入口后，该值
        # 不再有用户可见意义，统一迁移为 false，避免旧配置影响后续版本。
        _set_runtime_config("app", "hide_config", False)
        tab_keys = {
            "llm": "LLM Settings Tab",
            "material": "Material API Tab",
            "tts": "Voiceover Service",
            "publish": "Auto-Publish Settings",
            "interface": "Interface Settings Tab",
            "keys": "Key Backup Tab",
            "cache": "Cache Management Tab",
        }
        settings_tab_targets = {key: tr(label) for key, label in tab_keys.items()}
        settings_tabs_key = localized_widget_key("settings_dialog_tabs")
        target_tab = st.session_state.pop("settings_dialog_target_tab", None)
        if target_tab == "llm":
            st.session_state["settings_llm_browse"] = app_settings.get(
                "llm_provider", DEFAULT_LLM_PROVIDER_ID
            )
        if target_tab == "tts":
            st.session_state["settings_tts_browse"] = st.session_state.pop(
                "settings_tts_target_provider", ui_settings.get("tts_server")
            )
        if target_tab in {"stock", "video", "image", "material"}:
            initialize_material_navigation(target_tab, app_settings)
        if target_tab in {"stock", "video", "image"}:
            target_tab = "material"
        active = target_tab or st.session_state.get("settings_active_tab", "llm")
        if active not in settings_tab_targets:
            active = "llm"
        if (
            target_tab
            or st.session_state.get(settings_tabs_key)
            not in settings_tab_targets.values()
        ):
            st.session_state[settings_tabs_key] = settings_tab_targets[active]
        panels = st.tabs(
            list(settings_tab_targets.values()),
            key=settings_tabs_key,
            on_change=remember_settings_tab,
            args=(settings_tabs_key, settings_tab_targets),
        )
        (
            middle_config_panel,
            right_config_panel,
            tts_config_panel,
            publish_config_panel,
            left_config_panel,
            key_backup_panel,
            cache_config_panel,
        ) = panels
        remember_settings_tab(settings_tabs_key, settings_tab_targets)
        if tts_config_panel.open:
            with tts_config_panel:
                render_tts_provider_manager(
                    tr=tr, locales=locales, on_filter_change=on_provider_filter_change,
                    on_activate=activate_settings_provider,
                )
        if publish_config_panel.open:
            with publish_config_panel:
                render_upload_post_settings(app_settings, tr=tr)
                render_supabird_settings(app_settings, tr=tr)
                render_vicevox_settings(app_settings, tr=tr)

        # 左侧面板 - 日志设置
        render_interface_settings(left_config_panel, ui_settings, is_desktop=is_desktop, tr=tr)

        if cache_config_panel.open:
            render_cache_management_settings(cache_config_panel, tr=tr)
        # 密钥恢复会写回配置并清除密码控件状态，必须在下面渲染这些控件之前执行。
        if key_backup_panel.open:
            _render_key_backup_settings(key_backup_panel, tr=tr)

        # 中间面板 - LLM 设置

        render_llm_settings(middle_config_panel, app_settings, tr=tr, tr_optional=tr_optional, locales=locales)

        # 素材来源设置
        render_material_settings(right_config_panel, app_settings, tr=tr, tr_optional=tr_optional)

    _save_runtime_config()
