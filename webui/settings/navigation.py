"""Settings navigation, provider activation and readiness shared with creation."""

import os
import time

import streamlit as st

from app.config import config
from app.models.llm_provider import get_llm_provider
from app.providers.material.registry import VIDEO_SOURCE_GROUPS, material_provider_labels
from app.providers.tts.registry import TTS_PROVIDER_LABELS, configured_tts_providers
from app.services import jalapeno_video
from webui.core.settings import _save_runtime_config, _set_runtime_config
from webui.core.widgets import localized_widget_key
from webui.settings.tts import tts_config_snapshots


def reset_provider_manager_filters():
    """Clear transient list controls, not the remembered provider or its fields."""
    for scope in ("llm", "ai_video", "ai_image", "stock_video", "tts"):
        st.session_state.pop(f"provider_manager_{scope}_search", None)
        prefix = f"provider_manager_{scope}_filter_"
        for key in list(st.session_state):
            if key.startswith(prefix):
                st.session_state.pop(key, None)


def dismiss_settings_dialog():
    """关闭设置弹窗，并确保下一次整页 rerun 不会再次自动打开。"""
    st.session_state["settings_dialog_open"] = False
    reset_provider_manager_filters()


def open_settings_dialog(target_tab=None):
    """打开设置弹窗，并可直接定位到指定业务标签页。"""
    if not st.session_state.get("settings_dialog_open", False):
        reset_provider_manager_filters()
    st.session_state["settings_dialog_open"] = True
    if target_tab:
        # 这里只保存稳定的业务 ID，不保存翻译文本；真正创建 tabs 前再根据
        # 当前界面语言解析 label，避免用户切换语言后旧文案成为非法选项。
        st.session_state["settings_dialog_target_tab"] = target_tab


def open_material_settings_dialog():
    """供视频来源组件回调使用：直接打开素材服务设置。"""
    open_settings_dialog("material")


def open_tts_settings_dialog(provider=None):
    if provider is None:
        provider = st.session_state.get(
            localized_widget_key("tts_server_select"),
            config.snapshot_config_with_pending(config.ui).get("tts_server"),
        )
    st.session_state["settings_tts_target_provider"] = provider
    open_settings_dialog("tts")


def remember_settings_tab(widget_key, targets):
    selected = st.session_state.get(widget_key)
    for target, label in targets.items():
        if selected == label:
            st.session_state["settings_active_tab"] = target
            break


def initialize_material_navigation(target, settings):
    groups = {
        group: providers
        for group, providers in VIDEO_SOURCE_GROUPS.items()
        if group != "local"
    }
    source = settings.get("video_source", "pexels")
    source_group = next(
        (group for group, providers in groups.items() if source in providers), None
    )
    explicit = {"stock": "stock_video", "video": "ai_video", "image": "ai_image"}.get(
        target
    )
    group = explicit or (source_group if target == "material" else None)
    group = group or st.session_state.get(
        "settings_material_group", source_group or "stock_video"
    )
    if group not in groups:
        group = "stock_video"
    remembered = dict(st.session_state.get("settings_material_providers", {}))
    if target == "material" and source_group:
        remembered[group] = source
    elif group not in remembered or remembered[group] not in groups[group]:
        remembered[group] = source if source in groups[group] else groups[group][0]
    st.session_state["settings_material_group"] = group
    st.session_state[localized_widget_key("provider_manager_material_group")] = group
    st.session_state["settings_material_providers"] = remembered


def current_material_provider_labels(*, tr_optional, settings=None):
    labels = material_provider_labels(lambda key: tr_optional(key, fallback_language="en"))
    # 仅选择器和配置页有对应的模型快照，任务进度不能套用当前配置。
    if settings is not None:
        model, _ = jalapeno_video.video_defaults(settings)
        name = {
            jalapeno_video.DEFAULT_MODEL: "MiniMax H3",
            jalapeno_video.HAPPYWAN_MODEL: "HappyWan",
            jalapeno_video.SEEDANCE_MODEL: "Seedance 2.5",
        }.get(model)
        if name:
            labels["jalapeno"] += f" · {name}"
    return labels


def claude_settings_status(settings):
    from webui.settings.provider_readiness import claude_cli_status

    return claude_cli_status(
        settings, st.session_state.get("settings_claude_verification"),
        now=time.monotonic(),
    )


def read_local_oauth_status(read_status):
    try:
        return bool(read_status())
    except (ValueError, OSError):
        return False


def material_provider_readiness(settings, *, codex_connected=None):
    from app.services import codex_oauth
    from webui.settings.provider_readiness import configured_material_providers

    if codex_connected is None:
        codex_connected = read_local_oauth_status(codex_oauth.account_status)
    return configured_material_providers(settings, VIDEO_SOURCE_GROUPS, codex_connected)


def llm_provider_readiness(settings):
    from app.services import chatgpt_oauth, codex_oauth, kimi_code_oauth
    from webui.settings.provider_readiness import configured_llm_providers

    oauth = {}
    for provider, read_status in (
        ("openai_codex", codex_oauth.account_status),
        ("openai_chatgpt", chatgpt_oauth.account_status),
        ("kimi_code", kimi_code_oauth.is_authorized),
    ):
        oauth[provider] = read_local_oauth_status(read_status)
    return configured_llm_providers(
        settings, oauth, claude_verified=claude_settings_status(settings) == "verified"
    )


def sync_provider_widgets(name, value):
    prefix = f"{name}_"
    for widget_key in list(st.session_state):
        if widget_key.startswith(prefix) and not widget_key.endswith("_component"):
            st.session_state[widget_key] = value
    st.session_state[localized_widget_key(name)] = value


def activate_settings_provider(section, selected):
    # Explicit selection also supports providers using environment credentials.
    if section == "llm":
        valid = isinstance(selected, str) and get_llm_provider(selected) is not None
    elif section == "tts":
        valid = selected in TTS_PROVIDER_LABELS
    else:
        valid = selected in VIDEO_SOURCE_GROUPS.get(section, ())
    if not valid:
        st.session_state["settings_provider_activation_error"] = True
        return
    st.session_state.pop("settings_provider_activation_error", None)
    if section == "llm":
        _set_runtime_config("app", "llm_provider", selected)
        sync_provider_widgets("main_llm_provider_select", selected)
        st.session_state["settings_llm_browse"] = selected
    elif section == "tts":
        _set_runtime_config("ui", "tts_server", selected)
        sync_provider_widgets("tts_server_select", selected)
        st.session_state["settings_tts_browse"] = selected
    else:
        _set_runtime_config("app", "video_source", selected)
        sync_provider_widgets("video_source_select", selected)
        remembered = dict(st.session_state.get("settings_material_providers", {}))
        remembered[section] = selected
        st.session_state["settings_material_providers"] = remembered
        st.session_state["settings_material_group"] = section
        st.session_state[localized_widget_key("provider_manager_material_group")] = section
    _save_runtime_config()


def on_provider_filter_change(
    scope, filter_key, providers, labels, selected, on_select, llm_groups, explicit_groups
):
    from webui.settings.provider_manager import provider_sections, select_visible_provider

    if st.session_state.get(filter_key) != "configured":
        return
    # Only an explicit filter change can navigate. Search and readiness updates
    # must never switch the form the user is editing.
    settings = config.snapshot_config_with_pending(config.app)
    if scope == "tts":
        configured = configured_tts_providers(tts_config_snapshots(), os.environ)
        active = config.snapshot_config_with_pending(config.ui).get("tts_server")
    else:
        readiness = (
            {"llm": llm_provider_readiness(settings)} if scope == "llm"
            else material_provider_readiness(settings)
        )
        configured = readiness.get(scope, ())
        active = settings.get("llm_provider" if scope == "llm" else "video_source")
    sections = provider_sections(
        providers, labels, configured, active,
        st.session_state.get(f"provider_manager_{scope}_search", ""),
        configured_only=True, llm_groups=llm_groups, explicit_groups=explicit_groups,
    )
    next_provider = select_visible_provider(sections, selected)
    if next_provider != selected:
        on_select(next_provider)


def select_llm_for_settings(provider):
    st.session_state["settings_llm_browse"] = provider


def select_material_for_settings(group, provider):
    remembered = dict(st.session_state.get("settings_material_providers", {}))
    remembered[group] = provider
    st.session_state["settings_material_providers"] = remembered
