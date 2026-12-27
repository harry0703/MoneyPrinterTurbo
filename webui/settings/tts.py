"""TTS provider settings, preserving provider-specific form and credential behavior."""

import os

import streamlit as st
from loguru import logger

from app.config import config
from app.providers.tts import minimax, voxcpm
from app.providers.tts.registry import (
    DEFAULT_CHATTERBOX_MODEL,
    DEFAULT_KOKORO_MODEL,
    MIMO_DEFAULT_TTS_MODEL,
    TTS_CONFIG_SECTIONS,
    TTS_MODEL_CHOICES,
    TTS_PROVIDER_GROUPS,
    TTS_PROVIDER_LABELS,
    configured_tts_providers,
)
from app.services import voice
from webui.core.settings import _set_runtime_config, credential_signature
from webui.core.widgets import localized_widget_key, save_setting_from_widget, stable_selectbox
from webui.settings.provider_manager import provider_guide_body
from webui.settings.provider_panel import (
    provider_manager_columns, render_provider_activation, render_provider_guide,
    render_provider_heading, render_provider_manager_list,
)


DEFAULT_CHATTERBOX_BASE_URL = "http://127.0.0.1:4123/v1"
DEFAULT_CHATTERBOX_VOICES = ["default-Female"]
DEFAULT_KOKORO_BASE_URL = "http://127.0.0.1:8880/v1"
# empty = ask the server for its voice list (GET {base_url}/audio/voices)
DEFAULT_KOKORO_VOICES: list[str] = []
DEFAULT_VOXCPM_BASE_URL = voxcpm.VOXCPM_DEFAULT_BASE_URL


def _parse_chatterbox_voices(voices):
    # Chatterbox 是自托管服务，音色列表由用户在 WebUI 中手动输入。
    # 这里统一兼容 TOML 数组和输入框里的逗号分隔字符串，避免下拉框、
    # 试听按钮和后续生成流程使用不同格式导致状态不一致。
    if isinstance(voices, str):
        return [v.strip() for v in voices.split(",") if v.strip()]
    return [str(v).strip() for v in voices or [] if str(v).strip()]


def _get_tts_provider_tips(provider_id, locales):
    # TTS 配置说明与 LLM Provider 采用相同维护策略：只维护中英文，
    # 其它界面语言统一回退英文，避免复制后长期不同步。
    ui_language = st.session_state.get("ui_language", "en")
    tips_language = ui_language if ui_language in {"zh", "en"} else "en"
    return (
        locales.get(tips_language, {})
        .get("Translation", {})
        .get(f"tts_provider_tips.{provider_id}", "")
    )


def _sync_minimax_tts_api_key_input():
    """
    同步 MiniMax TTS 密码控件，并返回当前有效 Key。

    TTS 专用 Key 为空时允许复用 MiniMax LLM Key。共享 Key 只用于当前控件和
    请求，不自动复制到 [minimax_tts]，避免同一凭证在配置文件中重复维护。
    """
    widget_key = "minimax_tts_api_key_input"
    tts_settings = config.snapshot_config_with_pending(config.minimax_tts)
    app_settings = config.snapshot_config_with_pending(config.app)
    configured_key = str(tts_settings.get("api_key", "") or "").strip()
    shared_key = str(
        app_settings.get("minimax_api_key", "") or os.getenv("MINIMAX_API_KEY", "") or ""
    ).strip()
    effective_key = configured_key or shared_key
    had_widget_state = widget_key in st.session_state
    entered_key = str(st.session_state.get(widget_key, "") or "").strip()
    last_signature = st.session_state.get("minimax_tts_displayed_key_signature")
    # A previously displayed shared key is not a new dedicated TTS key.
    if (
        had_widget_state and last_signature is not None
        and credential_signature(entered_key) == last_signature
        and entered_key != effective_key
    ):
        st.session_state[widget_key] = effective_key
        entered_key = effective_key

    if not entered_key and effective_key:
        # 浏览器重连可能重放空密码状态。恢复已配置凭证，防止空值覆盖配置，
        # 同时确保当前 rerun 的试听请求可以直接使用有效 Key。
        st.session_state[widget_key] = effective_key
        entered_key = effective_key
        if had_widget_state:
            logger.debug("restored MiniMax TTS API key after empty session replay")
    elif not had_widget_state:
        st.session_state[widget_key] = effective_key
        entered_key = effective_key

    if entered_key and entered_key != effective_key:
        _set_runtime_config("minimax_tts", "api_key", entered_key)

    st.session_state["minimax_tts_displayed_key_signature"] = credential_signature(entered_key)
    return entered_key


def _render_minimax_connection_fields(*, tr):
    """Configure credentials and model without loading the voice catalog."""
    _sync_minimax_tts_api_key_input()
    st.text_input(
        tr("MiniMax TTS API Key"), type="password",
        key="minimax_tts_api_key_input", on_change=_sync_minimax_tts_api_key_input,
    )
    settings = config.snapshot_config_with_pending(config.minimax_tts)
    dedicated_key = str(settings.get("api_key", "") or "").strip()
    endpoints = [minimax.MINIMAX_TTS_GLOBAL_URL, minimax.MINIMAX_TTS_CN_URL]
    endpoint = minimax.get_minimax_tts_endpoint(
        tts_settings=settings,
        app_settings=config.snapshot_config_with_pending(config.app),
    )
    if endpoint not in endpoints:
        endpoint = minimax.MINIMAX_TTS_GLOBAL_URL
    # A shared LLM credential must use the corresponding LLM region.
    _render_tts_model_choice(
        "minimax_tts", "base_url", "MiniMax TTS Endpoint",
        "minimax_tts_endpoint_select", endpoints, endpoint,
        disabled=not dedicated_key, display_value=endpoint, tr=tr,
    )
    _render_provider_model_choice("minimax-tts", "MiniMax TTS Model", "minimax_tts_model_select", tr=tr)


def _sync_elevenlabs_api_key_input():
    """
    同步 ElevenLabs 密码控件、持久化配置和环境变量，并返回当前有效 Key。

    Streamlit 在浏览器标签页连接到重启后的服务时，可能重放一个空的密码控件
    状态。这个空值无法与用户主动清空可靠区分，因此当配置文件或环境变量仍有
    Key 时，优先恢复有效值，防止空状态覆盖配置并确保本次 rerun 能立即加载
    音色。需要彻底删除 Key 时应修改配置文件或环境变量，避免重连误判。
    """
    widget_key = "elevenlabs_api_key_input"
    settings = config.snapshot_config_with_pending(config.elevenlabs)
    configured_key = str(settings.get("api_key", "") or "").strip()
    env_key = os.getenv("ELEVENLABS_API_KEY", "").strip()
    effective_key = configured_key or env_key
    had_widget_state = widget_key in st.session_state
    entered_key = str(st.session_state.get(widget_key, "") or "").strip()

    if not entered_key and effective_key:
        # 重连后的空状态不能覆盖有效凭证，同时必须在渲染音色列表之前恢复，
        # 否则配置文件虽然没有被清空，当前页面仍会使用空 Key 请求 ElevenLabs。
        st.session_state[widget_key] = effective_key
        entered_key = effective_key
        if had_widget_state:
            logger.debug("restored ElevenLabs API key after empty session replay")
    elif not had_widget_state:
        # 先初始化再创建控件，避免同时传 value 和 session_state 触发 Streamlit
        # 的默认值冲突警告；没有任何 Key 时初始化为空即可。
        st.session_state[widget_key] = entered_key

    if entered_key and entered_key != effective_key:
        # 用户主动输入的新值才落入 config.toml。环境变量作为有效值回填时不会
        # 被复制到文件，容器或部署平台注入的密钥仍只保留在运行环境中。
        for cache_key in list(st.session_state.keys()):
            if str(cache_key).startswith("elevenlabs_voices_"):
                del st.session_state[cache_key]
        _set_runtime_config("elevenlabs", "api_key", entered_key)

    return entered_key


def _sync_voxcpm_api_key_input():
    """恢复 VoxCPM 密码控件在重连时被 Streamlit 重放的空状态。"""
    widget_key = "voxcpm_api_key_input"
    settings = config.snapshot_config_with_pending(config.voxcpm)
    configured_key = str(settings.get("api_key", "") or "").strip()
    had_widget_state = widget_key in st.session_state
    entered_key = str(st.session_state.get(widget_key, "") or "").strip()

    if not entered_key and configured_key:
        # 浏览器重连可能重放空密码状态。保留已保存凭据，避免本次 rerun
        # 通过 _set_runtime_config 把 config.toml 中的有效 Key 覆盖为空。
        st.session_state[widget_key] = configured_key
        entered_key = configured_key
        if had_widget_state:
            logger.debug("restored VoxCPM API key after empty session replay")
    elif not had_widget_state:
        st.session_state[widget_key] = entered_key

    return entered_key


def _save_voxcpm_api_key_input():
    # Retain the existing protection against an empty password replay.
    _set_runtime_config("voxcpm", "api_key", _sync_voxcpm_api_key_input())


def _render_elevenlabs_api_key_input(label_key, *, tr):
    """
    渲染 ElevenLabs TTS 与配乐共用的唯一 API Key 输入状态。

    同一页面若为 TTS 和配乐分别使用两个 widget key，Streamlit 会各自保留旧值，
    后渲染的输入框还会覆盖共享配置。这里统一使用一个 key，并集中处理环境变量
    回填、配置更新和音色缓存失效，确保界面显示与后台任务始终读取同一个值。
    """
    _sync_elevenlabs_api_key_input()
    return st.text_input(
        tr(label_key),
        type="password",
        key="elevenlabs_api_key_input",
        on_change=_sync_elevenlabs_api_key_input,
    ).strip()


def _save_shared_tts_key(provider_id, key):
    _set_runtime_config("app", f"{provider_id}_api_key", st.session_state[key])
    st.session_state.pop(f"{provider_id}_api_key_input", None)


def _render_shared_tts_key(provider_id, label):
    key = f"{provider_id}_tts_api_key_input"
    settings = config.snapshot_config_with_pending(config.app)
    st.session_state[key] = settings.get(f"{provider_id}_api_key", "")
    st.text_input(
        label, type="password", key=key,
        on_change=_save_shared_tts_key, args=(provider_id, key),
    )


def tts_config_snapshots():
    return {
        name: config.snapshot_config_with_pending(getattr(config, name))
        for name in TTS_CONFIG_SECTIONS
    }


def _render_tts_text_field(section, field, label, key, *, tr, default="", password=False,
                           placeholder=None, transform=str.strip, display=str):
    """Render a settings-only field; browsing must not write configuration."""
    settings = config.snapshot_config_with_pending(getattr(config, section))
    value = settings.get(field, default)
    st.session_state[key] = display(value if value is not None else default)
    st.text_input(
        tr(label), key=key, type="password" if password else "default",
        placeholder=placeholder, on_change=save_setting_from_widget,
        args=(section, field, key, transform),
    )


def _render_provider_model_choice(provider, label, key, *, tr):
    section, field, options, default = TTS_MODEL_CHOICES[provider]
    _render_tts_model_choice(section, field, label, key, options, default, tr=tr)


def _render_tts_model_choice(section, field, label, key, options, default, *, tr,
                             disabled=False, display_value=None):
    settings = config.snapshot_config_with_pending(getattr(config, section))
    value = display_value if display_value is not None else settings.get(field, default)
    if value not in options:
        value = default
    widget_key = localized_widget_key(key)
    st.session_state[widget_key] = value
    stable_selectbox(
        tr(label), options=list(options), default_value=value, key=key,
        disabled=disabled, on_change=save_setting_from_widget,
        args=(section, field, widget_key, lambda value: value),
    )


def _render_self_hosted_tts_form(provider, *, tr):
    # Existing keys preserve credential backup, config.toml and widget migration.
    base_url = DEFAULT_CHATTERBOX_BASE_URL if provider == "chatterbox" else DEFAULT_KOKORO_BASE_URL
    model = DEFAULT_CHATTERBOX_MODEL if provider == "chatterbox" else DEFAULT_KOKORO_MODEL
    voices = DEFAULT_CHATTERBOX_VOICES if provider == "chatterbox" else DEFAULT_KOKORO_VOICES
    label = "Chatterbox" if provider == "chatterbox" else "Kokoro"
    _render_tts_text_field(
        provider, "base_url", f"{label} Base URL", f"{provider}_base_url_input",
        tr=tr, default=base_url, placeholder=tr(f"{label} Base URL Placeholder"),
    )
    _render_tts_text_field(
        provider, "api_key", f"{label} API Key", f"{provider}_api_key_input", tr=tr, password=True,
    )
    _render_tts_text_field(
        provider, "model_id", f"{label} Model", f"{provider}_model_input",
        tr=tr, default=model, transform=lambda value: value.strip() or model,
    )
    _render_tts_text_field(
        provider, "voices", f"{label} Voices", f"{provider}_voices_input",
        tr=tr, default=voices, placeholder=tr(f"{label} Voices Placeholder"),
        transform=_parse_chatterbox_voices,
        display=lambda value: ", ".join(_parse_chatterbox_voices(value)),
    )


def _render_tts_provider_form(provider, *, tr):
    """One configuration surface for all TTS providers; no synthesis or discovery."""
    if provider == "azure-tts-v1":
        st.caption(tr("TTS No Key Required"))
    elif provider == "azure-tts-v2":
        _render_tts_text_field("azure", "speech_region", "Speech Region", "azure_speech_region_input", tr=tr)
        _render_tts_text_field("azure", "speech_key", "Speech Key", "azure_speech_key_input", tr=tr, password=True)
    elif provider == "siliconflow":
        _render_tts_text_field("siliconflow", "api_key", "SiliconFlow API Key", "siliconflow_api_key_input", tr=tr, password=True)
    elif provider == "gemini-tts":
        _render_shared_tts_key("gemini", tr("Gemini API Key"))
    elif provider == "mimo-tts":
        _render_shared_tts_key("mimo", tr("MiMo API Key"))
        _render_tts_text_field("app", "mimo_tts_model_name", "Model Name", "mimo_tts_model_name_input", tr=tr, default=MIMO_DEFAULT_TTS_MODEL)
    elif provider == "minimax-tts":
        _render_minimax_connection_fields(tr=tr)
    elif provider == "elevenlabs":
        _render_elevenlabs_api_key_input("ElevenLabs API Key", tr=tr)
        _render_provider_model_choice("elevenlabs", "ElevenLabs Model", "elevenlabs_model_select", tr=tr)
    elif provider == "fish_audio":
        _render_tts_text_field("fish_audio", "api_key", "Fish Audio API Key", "fish_audio_api_key_input", tr=tr, password=True)
        _render_provider_model_choice("fish_audio", "Fish Audio Model", "fish_audio_model_select", tr=tr)
    elif provider == "voxcpm":
        _sync_voxcpm_api_key_input()
        st.text_input(tr("VoxCPM API Key"), type="password", key="voxcpm_api_key_input",
                      on_change=_save_voxcpm_api_key_input)
        _render_tts_text_field("voxcpm", "model_id", "VoxCPM Model ID", "voxcpm_model_id_input",
                               tr=tr, placeholder=tr("VoxCPM Model ID Placeholder"))
        _render_tts_text_field("voxcpm", "base_url", "VoxCPM Base URL", "voxcpm_base_url_input",
                               tr=tr, default=DEFAULT_VOXCPM_BASE_URL, placeholder=DEFAULT_VOXCPM_BASE_URL,
                               transform=lambda value: (value.strip() or DEFAULT_VOXCPM_BASE_URL).rstrip("/"))
    elif provider == "aniwaffle":
        _render_tts_text_field("aniwaffle", "api_key", "Aniwaffle API Key", "aniwaffle_api_key_input", tr=tr, password=True)
        _render_provider_model_choice("aniwaffle", "Aniwaffle Model", "aniwaffle_model_select", tr=tr)
    elif provider in {"useapi-kling", "useapi-vids", "useapi-minimax", "useapi-mureka"}:
        # One token for all four voices; the useapi.net material sources and
        # background music read the same setting.
        _render_tts_text_field("app", "useapi_api_token", "useapi.net API Token", "useapi_tts_api_token_input", tr=tr, password=True)
    elif provider in {"chatterbox", "kokoro"}:
        _render_self_hosted_tts_form(provider, tr=tr)


def _select_tts_for_settings(provider):
    st.session_state["settings_tts_browse"] = provider


def render_tts_provider_manager(*, tr, locales, on_filter_change, on_activate):
    active = config.snapshot_config_with_pending(config.ui).get("tts_server")
    if not isinstance(active, str) or not active or voice.is_no_voice(active):
        active = "azure-tts-v1"
    selected = st.session_state.get("settings_tts_browse", active)
    if selected not in TTS_PROVIDER_LABELS:
        selected = active if active in TTS_PROVIDER_LABELS else "azure-tts-v1"
    st.session_state["settings_tts_browse"] = selected
    provider_list, form, guide = provider_manager_columns("tts")
    heading = form.container(gap=None)
    with form:
        _render_tts_provider_form(selected, tr=tr)
    configured = configured_tts_providers(tts_config_snapshots(), os.environ)
    overrides = {"azure-tts-v1": tr("TTS No Key Required")}
    with provider_list:
        render_provider_manager_list(
            "tts", tuple(TTS_PROVIDER_LABELS), TTS_PROVIDER_LABELS, configured,
            active, selected, _select_tts_for_settings,
            tr=tr, on_filter_change=on_filter_change,
            explicit_groups=TTS_PROVIDER_GROUPS, status_overrides=overrides,
        )
    render_provider_heading(
        heading, TTS_PROVIDER_LABELS[selected], selected, active, configured,
        tr=tr, status_override=overrides.get(selected),
    )
    tips = _get_tts_provider_tips(selected, locales)
    if tips:
        render_provider_guide(guide, provider_guide_body(tips), tr=tr)
    render_provider_activation(
        form, "tts", selected, active, tr=tr, on_activate=on_activate,
    )


def initialize_active_tts_defaults(provider):
    # Preserve the original main-page recovery rule for unsupported or empty
    # persisted model choices. Never rewrite an inactive provider just by browsing.
    choice = TTS_MODEL_CHOICES.get(provider)
    if choice is not None:
        section, field, options, default = choice
        settings = config.snapshot_config_with_pending(getattr(config, section))
        if settings.get(field) not in options:
            _set_runtime_config(section, field, default)

    # Older minimal config.toml files may omit local service fields. Match
    # the former main-panel defaults only when a provider is actually used.
    if provider not in {"chatterbox", "kokoro"}:
        return
    settings = config.snapshot_config_with_pending(getattr(config, provider))
    defaults = (
        (DEFAULT_CHATTERBOX_BASE_URL, DEFAULT_CHATTERBOX_MODEL, DEFAULT_CHATTERBOX_VOICES)
        if provider == "chatterbox"
        else (DEFAULT_KOKORO_BASE_URL, DEFAULT_KOKORO_MODEL, DEFAULT_KOKORO_VOICES)
    )
    for key, default in zip(("base_url", "model_id", "voices"), defaults):
        if key not in settings:
            _set_runtime_config(provider, key, default)
