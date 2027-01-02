"""Apply saved creation parameters before Streamlit creates their widgets."""

import os

import streamlit as st
from loguru import logger

from app.models.schema import ImageMotion, VideoAspect, VideoFitMode, VideoTransitionMode
from app.providers.tts.registry import TTS_PROVIDERS
from app.services import llm, voice
from app.utils import utils
from webui.core.widgets import _set_stable_widget_value, reset_upload_widgets, upload_widget_key
from webui.features.audio import VOICE_MODE_NONE, VOICE_MODE_TTS, VOICE_MODE_UPLOAD
from webui.features.audio.tts_providers import remember_tts_voice, unavailable_restored_provider
from webui.features.audio.voxcpm_panel import reset_voxcpm_inputs
from webui.features.tasks.restore import _build_restore_upload_requirements
from webui.settings.navigation import sync_provider_widgets


def apply_pending_task_restore(*, tr):
    payload = st.session_state.pop("task_restore_payload", None)
    if not payload:
        return False

    if not _apply_restored_params(payload["params"], tr=tr):
        return False
    # The files on the page belong to whatever was edited last. A preset has no
    # task of its own, so importing one leaves them in place.
    reset_upload_widgets()
    st.session_state["task_restore_succeeded"] = True
    logger.info(f"restored task configuration: {payload['task_id']}")
    return True



def _apply_restored_params(params, *, tr):
    """
    把一份完整的生成参数写回页面控件状态。

    历史任务恢复和设置预设导入使用同一份参数模型，因此共用同一个实现，避免
    新增字段时只更新其中一条路径。调用方必须在渲染任何控件之前执行，否则
    Streamlit 会拒绝修改已经实例化的控件状态。
    """
    unavailable = unavailable_restored_provider(params)
    if unavailable:
        st.error(tr("Restore Material Provider Unavailable" if unavailable == "material" else "Restore TTS Provider Unavailable"))
        return False
    video_terms = params.get("video_terms") or ""
    if isinstance(video_terms, list):
        video_terms = ", ".join(str(term) for term in video_terms)

    # 文案与高级脚本设置。
    st.session_state["video_subject"] = params.get("video_subject") or ""
    st.session_state["video_script"] = params.get("video_script") or ""
    st.session_state["video_terms"] = str(video_terms)
    _set_stable_widget_value(
        "script_language_select", params.get("video_language") or ""
    )
    st.session_state["paragraph_number_input"] = params.get("paragraph_number", 1)
    st.session_state["video_script_prompt"] = params.get("video_script_prompt") or ""
    st.session_state["custom_system_prompt"] = (
        params.get("custom_system_prompt") or llm.DEFAULT_SCRIPT_SYSTEM_PROMPT
    )

    # 视频设置。素材上传控件不能由服务端写入，因此本地素材需要用户重新选择。
    video_source = params.get("video_source") or "pexels"
    _set_stable_widget_value("video_source_select", video_source)
    _set_stable_widget_value(
        "video_concat_mode_select", params.get("video_concat_mode") or "random"
    )
    _set_stable_widget_value(
        "video_transition_mode_select",
        params.get("video_transition_mode") or VideoTransitionMode.none.value,
    )
    _set_stable_widget_value(
        f"video_aspect_for_{video_source}",
        params.get("video_aspect") or VideoAspect.portrait.value,
    )
    _set_stable_widget_value(
        "video_fit_mode_select",
        params.get("video_fit_mode") or VideoFitMode.cover.value,
    )
    _set_stable_widget_value(
        "image_motion_select", params.get("image_motion") or ImageMotion.zoom.value
    )
    _set_stable_widget_value(
        "video_clip_duration_select", params.get("video_clip_duration", 3)
    )
    # API 可以写入超过 WebUI 范围的速度，任务生成阶段会安全归一化，但历史记录仍
    # 可能保留原值。恢复任务前再次归一化，避免给 Streamlit slider 注入越界值、
    # NaN 或无穷值导致控件状态异常。
    st.session_state["clip_speed"] = utils.normalize_clip_speed(
        params.get("video_clip_speed", 1.0)
    )
    st.session_state["clip_speed_restores"] = (
        st.session_state.get("clip_speed_restores", 0) + 1
    )
    _set_stable_widget_value("video_count_select", params.get("video_count", 1))
    st.session_state["match_materials_to_script"] = bool(
        params.get("match_materials_to_script", False)
    )

    # 音频设置。TTS server 未写入旧任务，根据历史 voice_name 推断。
    voice_name = params.get("voice_name") or voice.NO_VOICE_NAME
    tts_server = voice.infer_tts_provider(voice_name)
    if params.get("custom_audio_file"):
        voice_mode = VOICE_MODE_UPLOAD
    elif voice.is_no_voice(voice_name):
        voice_mode = VOICE_MODE_NONE
    else:
        voice_mode = VOICE_MODE_TTS
    _set_stable_widget_value("voice_mode_control", voice_mode)
    if tts_server in TTS_PROVIDERS:
        sync_provider_widgets("tts_server_select", tts_server)
        _set_stable_widget_value(f"speech_synthesis_select_{tts_server}", voice_name)
        st.session_state["tts_voice_by_provider"] = remember_tts_voice(
            st.session_state.get("tts_voice_by_provider", {}), tts_server, voice_name,
        )
    _set_stable_widget_value("voice_volume_select", params.get("voice_volume", 1.0))
    _set_stable_widget_value("voice_rate_select", params.get("voice_rate", 1.0))
    bgm_type = params.get("bgm_type") or ""
    _set_stable_widget_value("bgm_type_select", bgm_type)
    # The music panel reloads the saved prompt and file after a source change.
    # Presets leave out custom files, so those keep the saved file.
    if bgm_type != "custom" or params.get("bgm_file"):
        st.session_state["last_rendered_bgm_type"] = bgm_type
    _set_stable_widget_value("bgm_volume_select", params.get("bgm_volume", 0.2))
    if bgm_type == "preset" and params.get("bgm_file"):
        # 预设歌曲控件使用文件名作为稳定业务值。历史任务可能保存绝对路径或
        # 相对路径，统一取 basename 后即可匹配当前安全枚举出的歌曲列表。
        _set_stable_widget_value(
            "preset_song_select", os.path.basename(str(params["bgm_file"]))
        )
    st.session_state["custom_bgm_file_input"] = params.get("bgm_file") or ""
    st.session_state["sonilo_bgm_prompt_input"] = (
        params.get("video_music_prompt") or params.get("sonilo_bgm_prompt") or ""
    )
    st.session_state["elevenlabs_music_prompt_input"] = (
        params.get("video_music_prompt") or ""
    )
    st.session_state["useapi_music_prompt_input"] = (
        params.get("video_music_prompt") or ""
    )

    # 字幕设置。对旧任务中的越界数值做最小限幅，避免 Slider 无法初始化。
    st.session_state["subtitle_enabled_checkbox"] = bool(
        params.get("subtitle_enabled", True)
    )
    _set_stable_widget_value("font_name_select", params.get("font_name") or "")
    _set_stable_widget_value(
        "subtitle_position_select", params.get("subtitle_position") or "bottom"
    )
    _set_stable_widget_value(
        "subtitle_display_mode_select", params.get("subtitle_display_mode") or "sentence"
    )
    _set_stable_widget_value(
        "subtitle_animation_select", params.get("subtitle_animation") or "none"
    )
    custom_position = min(100.0, max(0.0, float(params.get("custom_position", 70.0))))
    st.session_state["custom_position_input"] = str(custom_position)
    st.session_state["font_color_picker"] = params.get("text_fore_color") or "#FFFFFF"
    st.session_state["font_size_slider"] = min(
        100, max(30, int(params.get("font_size", 60)))
    )
    st.session_state["stroke_color_picker"] = params.get("stroke_color") or "#000000"
    st.session_state["stroke_width_slider"] = min(
        10.0, max(0.0, float(params.get("stroke_width", 1.5)))
    )
    background_color = params.get("text_background_color")
    background_enabled = bool(background_color)
    st.session_state["subtitle_background_enabled_checkbox"] = background_enabled
    if isinstance(background_color, str):
        st.session_state["subtitle_background_color_picker"] = background_color
    st.session_state["rounded_subtitle_background_checkbox"] = bool(
        params.get("rounded_subtitle_background", False) and background_enabled
    )

    st.session_state.pop(upload_widget_key("local_video_materials_uploader"), None)
    # 历史任务只保存素材路径，不能保证这些文件在当前环境仍然存在。
    # 同时清空当前页面已缓存的上传素材，避免恢复后误用另一个任务的文件。
    st.session_state["local_video_materials"] = []
    st.session_state.pop(upload_widget_key("custom_audio_file_uploader"), None)
    reset_voxcpm_inputs()
    st.session_state.pop(upload_widget_key("custom_bgm_uploader"), None)
    st.session_state.pop("custom_bgm_validation", None)
    st.session_state["task_restore_upload_requirements"] = (
        _build_restore_upload_requirements(params)
    )

    return True



def apply_pending_settings_preset(*, tr):
    """在渲染任何控件之前应用已导入的预设。"""
    preset_params = st.session_state.pop("settings_preset_payload", None)
    if not preset_params:
        return False

    if not _apply_restored_params(preset_params, tr=tr):
        return False
    logger.info("applied imported settings preset")
    return True
