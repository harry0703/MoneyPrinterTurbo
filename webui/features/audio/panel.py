"""Creation-time voice settings, catalogs, previews, and background music."""

import os

import streamlit as st
from loguru import logger

from app.config import config
from app.providers.tts import azure, elevenlabs, fish_audio, gemini, mimo, self_hosted, siliconflow, voxcpm
from app.providers.tts.registry import (
    TTS_MODEL_CHOICES, TTS_PROVIDERS, TTS_PROVIDER_GROUPS, TTS_PROVIDER_LABELS,
    configured_tts_providers, effective_tts_model_choices, resolve_fallback_credential,
    tts_model_descriptions,
)
from app.providers.tts.voices import describe_voices
from app.services import voice
from webui.components.grouped_select import grouped_selectbox
from webui.core.settings import _saved_ui_choice, _set_runtime_config, credential_signature
from webui.core.widgets import localized_widget_key, stable_selectbox
from webui.features.audio import VOICE_MODE_NONE, VOICE_MODE_TTS, VOICE_MODE_UPLOAD
from webui.features.audio.bgm_panel import render_background_music_settings
from webui.features.audio.preview import render_voice_preview
from webui.features.audio.tts_providers import remember_tts_voice
from webui.features.audio.useapi_panel import (
    get_useapi_kling_voice_options, get_useapi_minimax_voice_options,
    get_useapi_mureka_voice_options, get_useapi_vids_voice_options, render_useapi_kling_emotion,
)
from webui.features.audio.voice_catalog import (
    get_aniwaffle_voice_options, get_kokoro_voice_options, refresh_voice_catalog, render_minimax_voice_catalog,
)
from webui.features.audio.voice_select import render_voice_select
from webui.features.audio.voiceover_panel import render_uploaded_voiceover, render_voice_mode
from webui.features.audio.voxcpm_panel import render_voxcpm_inputs
from webui.settings.tts import initialize_active_tts_defaults, tts_config_snapshots


def voice_rate_not_supported_help(tts_server, voice_name, *, tr):
    """Keep the saved speed when a provider has no numeric speed setting."""
    inferred = voice.infer_tts_provider(voice_name) if voice_name else None
    for provider in (tts_server, inferred):
        spec = TTS_PROVIDERS.get(provider)
        if spec and spec.speed_help:
            return tr(spec.speed_help)
    return ""


def render_audio_settings(panel, params, *, tr, locales, open_tts_settings, sync_provider_widgets):
    """渲染音频设置并返回上传音频与当前配音模式。"""
    with panel:
        with st.container(border=True):
            st.write(tr("Audio Settings"))

            # 配音方式是音频设置的一级状态，负责明确区分自动配音、用户上传和无配音。
            # 旧配置没有 voice_mode 时，根据原 tts_server 的无配音哨兵保持兼容。
            ui_settings = config.snapshot_config_with_pending(config.ui)
            saved_tts_server = ui_settings.get("tts_server", "azure-tts-v1")
            saved_voice_mode = ui_settings.get("voice_mode")
            voice_mode = render_voice_mode(
                saved_voice_mode, saved_tts_server=saved_tts_server, tr=tr
            )
            tts_mode_enabled = voice_mode == VOICE_MODE_TTS

            # Provider 下拉只负责选择自动配音服务；无配音已经由上方模式控制，
            # 不再作为 TTS Provider 混入列表，避免两个入口表达同一状态。
            if (
                not isinstance(saved_tts_server, str)
                or not saved_tts_server
                or voice.is_no_voice(saved_tts_server)
            ):
                saved_tts_server = "azure-tts-v1"

            if tts_mode_enabled:
                from webui.settings.provider_manager import (
                    include_unavailable_provider,
                    provider_option_statuses,
                )

                sections = tts_config_snapshots()
                configured = configured_tts_providers(sections, os.environ)
                statuses, notes = provider_option_statuses(
                    TTS_PROVIDER_LABELS, configured,
                    tr("Provider Configured"), tr("Provider Configure First"),
                    optional=("azure-tts-v1",),
                )
                descriptions = tts_model_descriptions(sections)
                descriptions.update(effective_tts_model_choices(sections, TTS_MODEL_CHOICES))
                visible_models = set(configured) | {
                    saved_tts_server,
                    st.session_state.get(localized_widget_key("tts_server_select")),
                }
                groups = [(tr(group), ids) for group, ids in TTS_PROVIDER_GROUPS]
                labels = dict(TTS_PROVIDER_LABELS)
                include_unavailable_provider(groups, labels, notes, saved_tts_server, tr)
                selected_tts_server = grouped_selectbox(
                    tr("Voiceover Service"),
                    groups=groups,
                    default_value=saved_tts_server,
                    key=localized_widget_key("tts_server_select"),
                    format_func=labels.__getitem__,
                    option_statuses=statuses,
                    option_descriptions={
                        provider: model for provider, model in descriptions.items()
                        if provider in visible_models
                    },
                    selection_notes=notes,
                    settings_label=tr("Configure Material Sources"),
                    on_settings=open_tts_settings,
                )
            else:
                # 非自动配音模式不渲染 TTS 控件，但保留上次选择，切回后可以继续使用。
                selected_tts_server = saved_tts_server

            if selected_tts_server != saved_tts_server:
                sync_provider_widgets("tts_server_select", selected_tts_server)
            _set_runtime_config("ui", "tts_server", selected_tts_server)

            if tts_mode_enabled:
                initialize_active_tts_defaults(selected_tts_server)

            minimax_voices = []
            minimax_voice_labels = {}
            minimax_voice_types = {}
            if tts_mode_enabled and selected_tts_server == "minimax-tts":
                minimax_voices, minimax_voice_labels, minimax_voice_types = (
                    render_minimax_voice_catalog(tr=tr)
                )

            # 根据选择的TTS服务器获取声音列表
            filtered_voices = []
            kling_catalog = []
            saved_voice_name = str(ui_settings.get("voice_name") or "")
            if tts_mode_enabled:
                remembered = st.session_state.get("tts_voice_by_provider", {})
                # Keep the previous provider's selected voice even after
                # Streamlit cleans up its now-hidden widget.
                if saved_voice_name and not voice.is_no_voice(saved_voice_name):
                    previous_provider = voice.infer_tts_provider(saved_voice_name)
                    # Explicit task/preset restoration already updated the
                    # session map; the older persisted value is only a seed.
                    if previous_provider not in remembered:
                        remembered = remember_tts_voice(
                            remembered, previous_provider, saved_voice_name,
                        )
                st.session_state["tts_voice_by_provider"] = remembered
                saved_voice_name = remembered.get(selected_tts_server, "")
            # Local/static catalogs share a simple table; remote catalogs
            # keep their existing provider-specific cache and refresh UX.
            local_catalogs = {
                "azure-tts-v1": azure.get_edge_voices,
                "azure-tts-v2": azure.get_azure_v2_voices,
                "siliconflow": siliconflow.get_siliconflow_voices,
                "gemini-tts": gemini.get_gemini_voices,
                "mimo-tts": mimo.get_mimo_voices,
                "chatterbox": self_hosted.get_chatterbox_voices,
                "fish_audio": fish_audio.get_fish_audio_voices,
                "voxcpm": voxcpm.get_voxcpm_voices,
            }
            if not tts_mode_enabled:
                # 上传音频和无配音模式不加载远程音色。
                filtered_voices = []
            elif selected_tts_server in local_catalogs:
                filtered_voices = local_catalogs[selected_tts_server]()
            elif selected_tts_server == "minimax-tts":
                filtered_voices = minimax_voices
            elif selected_tts_server == "elevenlabs":
                # The creation page reads effective credentials; only the settings
                # form owns the password widget and writes changes.
                saved_elevenlabs_api_key = resolve_fallback_credential(
                    "elevenlabs", tts_config_snapshots(), os.environ
                )
                cache_key = f"elevenlabs_voices_{credential_signature(saved_elevenlabs_api_key)}"
                refresh = st.button(
                    tr("Refresh Voice Catalog"), key="refresh_elevenlabs_voice_catalog",
                    icon=":material/refresh:", disabled=not saved_elevenlabs_api_key,
                )
                if saved_elevenlabs_api_key:
                    catalog = refresh_voice_catalog(
                        st.session_state.get(cache_key),
                        lambda: elevenlabs.get_elevenlabs_voices(saved_elevenlabs_api_key),
                        force=refresh,
                    )
                    st.session_state[cache_key] = catalog
                    filtered_voices = list(catalog["voices"])
                    if catalog["unavailable"]:
                        st.warning(tr("ElevenLabs Voice Catalog Unavailable"))
                # ElevenLabs lists favorites, not every accessible voice. A saved
                # ID may be absent even after a successful catalog request.
                if (
                    voice.is_elevenlabs_voice(saved_voice_name or "")
                    and saved_voice_name not in filtered_voices
                ):
                    filtered_voices.insert(0, saved_voice_name)
            elif selected_tts_server == "kokoro":
                filtered_voices = get_kokoro_voice_options(saved_voice_name, tr=tr)
            elif selected_tts_server == "aniwaffle":
                filtered_voices, saved_voice_name = get_aniwaffle_voice_options(saved_voice_name, tr=tr)
            elif selected_tts_server == "useapi-kling":
                filtered_voices, kling_catalog = get_useapi_kling_voice_options(
                    saved_voice_name, tr=tr
                )
            elif selected_tts_server == "useapi-vids":
                filtered_voices = get_useapi_vids_voice_options(saved_voice_name)
            elif selected_tts_server == "useapi-minimax":
                filtered_voices = get_useapi_minimax_voice_options(saved_voice_name, tr=tr)
            elif selected_tts_server == "useapi-mureka":
                filtered_voices = get_useapi_mureka_voice_options(saved_voice_name, tr=tr)
            elif selected_tts_server in TTS_PROVIDER_LABELS:
                logger.error(f"No voice catalog registered for TTS provider: {selected_tts_server}")

            voice_options = describe_voices(
                selected_tts_server, filtered_voices,
                minimax_labels=minimax_voice_labels,
                minimax_types=minimax_voice_types,
                gemini_styles=dict(gemini.GEMINI_TTS_VOICES),
            )

            # Preserve the existing explicit legacy Gemini migration. The
            # presentation adapter itself never rewrites an identity.
            if (
                selected_tts_server == "gemini-tts"
                and saved_voice_name not in filtered_voices
            ):
                saved_gemini_voice = gemini.parse_gemini_voice_name(saved_voice_name)
                saved_voice_name = next(
                    (
                        candidate
                        for candidate in filtered_voices
                        if gemini.parse_gemini_voice_name(candidate) == saved_gemini_voice
                    ),
                    saved_voice_name,
                )

            # The voice picker returns the exact ID expected by previews,
            # config, task restore and synthesis.
            if tts_mode_enabled and voice_options:
                voice_name = render_voice_select(
                    voice_options, selected_tts_server, saved_voice_name,
                    script_language=params.video_language,
                    ui_language=st.session_state["ui_language"],
                    translate=tr, stable_selectbox=stable_selectbox,
                    localized_key=localized_widget_key,
                )

                if selected_tts_server == "minimax-tts":
                    custom_voice_id = str(voice_name or "").strip()
                    if custom_voice_id and not voice.is_minimax_voice(custom_voice_id):
                        voice_name = f"minimax:{custom_voice_id}"
                    if voice.is_minimax_voice(voice_name):
                        _set_runtime_config(
                            "minimax_tts",
                            "voice_id",
                            voice_name.split(":", 1)[1],
                        )
                elif selected_tts_server == "useapi-kling":
                    render_useapi_kling_emotion(kling_catalog, voice_name, tr=tr)

                params.voice_name = voice_name
                if not voice.is_no_voice(voice_name):
                    # 占位 sentinel 仅用于非自动模式的禁用展示，不覆盖用户上一次
                    # 真正选择的音色，切回自动配音后可以恢复原设置。
                    _set_runtime_config("ui", "voice_name", voice_name)
                    st.session_state["tts_voice_by_provider"] = remember_tts_voice(
                        st.session_state.get("tts_voice_by_provider", {}),
                        selected_tts_server, voice_name,
                    )
            elif tts_mode_enabled:
                # 如果没有声音可选，显示提示信息
                st.warning(
                    tr(
                        "No voices available for the selected TTS server. Please select another server."
                    )
                )
                voice_name = ""
                params.voice_name = ""
                # A missing catalog is not evidence that a saved voice was
                # removed. The current task has no valid voice, but retain the
                # user's previous configuration for later retry or switch-back.
            else:
                # 非自动配音模式不显示音色控件，只复用保存值维持参数结构稳定。
                voice_name = saved_voice_name or voice.NO_VOICE_NAME
                params.voice_name = voice_name

            # Reference and prompt audio are per-task creative inputs, not
            # provider configuration. Keep them on the creation page.
            if tts_mode_enabled and selected_tts_server == "voxcpm":
                render_voxcpm_inputs(tr=tr)

            # 三种模式只渲染当前任务真正需要的控件。自动配音可调音量和语速；
            # 上传音频只需要文件和音量；无配音不再展示无效设置。
            params.voice_name = (
                voice.NO_VOICE_NAME if voice_mode == VOICE_MODE_NONE else voice_name
            )
            params.voice_volume = 1.0
            params.voice_rate = 1.0
            uploaded_audio_file = None
            voice_volume_options = [0.6, 0.8, 1.0, 1.2, 1.5, 2.0, 3.0, 4.0, 5.0]
            voice_rate_options = [0.8, 0.9, 1.0, 1.1, 1.2, 1.3, 1.5, 1.8, 2.0]

            if tts_mode_enabled:
                voice_control_cols = st.columns(2)
                with voice_control_cols[0]:
                    params.voice_volume = stable_selectbox(
                        tr("Voiceover Volume"),
                        options=voice_volume_options,
                        default_value=_saved_ui_choice(
                            "voice_volume", voice_volume_options, 1.0
                        ),
                        key="voice_volume_select",
                        format_func=lambda value: f"{int(value * 100)}%",
                        help=tr("Voiceover Volume Help"),
                    )

                with voice_control_cols[1]:
                    speed_not_supported_help = voice_rate_not_supported_help(
                        selected_tts_server, voice_name, tr=tr
                    )
                    params.voice_rate = stable_selectbox(
                        tr("Voiceover Speed"),
                        options=voice_rate_options,
                        default_value=_saved_ui_choice(
                            "voice_rate", voice_rate_options, 1.0
                        ),
                        key="voice_rate_select",
                        format_func=lambda value: f"{value:.1f}×",
                        help=speed_not_supported_help or tr("Voiceover Speed Help"),
                        disabled=bool(speed_not_supported_help),
                    )
                _set_runtime_config("ui", "voice_volume", params.voice_volume)
                _set_runtime_config("ui", "voice_rate", params.voice_rate)

                # 试听必须位于音量和语速控件之后，确保调用使用当前控件值。
                render_voice_preview(
                    params,
                    voice_options,
                    selected_tts_server,
                    voice_name, locales=locales, tr=tr,
                )
            elif voice_mode == VOICE_MODE_UPLOAD:
                uploaded_audio_file = render_uploaded_voiceover(
                    params, voice_volume_options, tr=tr
                )
            uploaded_bgm_file = render_background_music_settings(
                params, tr=tr, open_tts_settings=open_tts_settings
            )
    return uploaded_audio_file, uploaded_bgm_file, voice_mode
