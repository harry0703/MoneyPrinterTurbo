"""Creation-time video model options, estimates, and charge confirmation scopes."""

import hashlib
import json
import math

import streamlit as st

from app.config import config
from app.services import hiapi_video, infistar_video, jalapeno_video, metaso_minimax, modelflare_video
from webui.core.settings import _set_runtime_config
from webui.core.widgets import localized_widget_key, save_setting_from_widget, stable_selectbox
from webui.features.audio import VOICE_MODE_UPLOAD
from webui.features.audio.duration import estimate_voiceover_duration_range


def render_wavespeed_video_settings(params, *, tr):
    """
    渲染 WaveSpeed 生成数量估算与计费确认。

    生成按条计费，提交前必须让用户看到大致会生成多少段。估算完全在本地
    完成：用配音时长估算区间除以片段时长得到需要覆盖的片段数。素材流程
    本身按需逐段生成、凑够所需时长即停，因此实际生成数以运行时为准，
    估算只用于量级提示，不参与任务执行。
    """
    clip_duration = max(int(params.video_clip_duration or 1), 1)
    video_count = max(int(params.video_count or 1), 1)
    estimated_range = estimate_voiceover_duration_range(
        str(params.video_script or ""),
        params.voice_rate,
    )
    if estimated_range:
        min_clips = max(math.ceil(estimated_range[0] * video_count / clip_duration), 1)
        max_clips = max(
            math.ceil(estimated_range[1] * video_count / clip_duration), min_clips
        )
        st.warning(
            tr("WaveSpeed Billing Notice").format(min=min_clips, max=max_clips)
        )
    else:
        st.warning(tr("WaveSpeed Billing Notice Without Script"))
    st.checkbox(
        tr("Confirm WaveSpeed Charge"),
        key="wavespeed_confirm_charge",
        help=tr("Confirm WaveSpeed Charge Help"),
    )


def render_seedance_video_settings(params, *, tr):
    """展示预计付费任务数量，并要求用户明确确认方舟生成费用。"""
    clip_duration = max(int(params.video_clip_duration or 1), 1)
    video_count = max(int(params.video_count or 1), 1)
    estimated_range = estimate_voiceover_duration_range(
        str(params.video_script or ""), params.voice_rate
    )
    if estimated_range:
        min_clips = max(math.ceil(estimated_range[0] * video_count / clip_duration), 1)
        max_clips = max(
            math.ceil(estimated_range[1] * video_count / clip_duration), min_clips
        )
        st.warning(
            tr("Volcano Engine Seedance Billing Notice").format(
                min=min_clips, max=max_clips
            )
        )
    else:
        st.warning(tr("Volcano Engine Seedance Billing Notice Without Script"))
    st.checkbox(
        tr("Confirm Volcano Engine Seedance Charge"),
        key="volcengine_seedance_confirm_charge",
        help=tr("Confirm Volcano Engine Seedance Charge Help"),
    )


def sync_jalapeno_charge_confirmation(params):
    """接入地址、模型、规格或有效 Key 变化后重新确认，避免沿用过期授权。"""
    snapshot = config.snapshot_config_with_pending(config.app)
    signature = jalapeno_charge_signature(params, snapshot)
    if st.session_state.get("jalapeno_charge_signature") != signature:
        st.session_state["jalapeno_confirm_charge"] = False
        st.session_state["jalapeno_charge_signature"] = signature


def jalapeno_charge_signature(params, snapshot):
    """使用同一快照检查费用确认，避免渲染与点击提交之间读取不同配置。"""
    return hashlib.sha256(json.dumps([
        jalapeno_video.get_api_key(snapshot),
        snapshot.get("jalapeno_video_base_url", ""),
        snapshot.get("jalapeno_video_model", ""),
        snapshot.get("jalapeno_video_resolution", ""),
        str(params.video_aspect), params.video_clip_duration, params.video_count,
    ]).encode()).hexdigest()


def render_infistar_model_selector(*, tr):
    """模型顺序固定为 Seedance、MiniMax、可灵；切换模型后重新确认费用。"""
    snapshot = config.snapshot_config_with_pending(config.app)
    configured = str(snapshot.get("infistar_video_model", "") or infistar_video.DEFAULT_MODEL)
    options = list(infistar_video.MODELS)
    if configured not in options:
        options.append(configured)
        st.error(tr("Infistar Video Invalid Model"))
    model = stable_selectbox(
        tr("Infistar Video Model"), options=options,
        default_value=configured, key="infistar_video_model_select",
        format_func=lambda value: infistar_video.MODELS.get(value, {"label": value})["label"],
    )
    if st.session_state.get("infistar_previous_video_model") != model:
        st.session_state["infistar_confirm_charge"] = False
        st.session_state["infistar_previous_video_model"] = model
    _set_runtime_config("app", "infistar_video_model", model)
    profile = infistar_video.MODELS.get(model)
    if profile:
        st.caption(tr("Infistar Video Specification").format(seconds=profile["seconds"], size=profile["size"]))
        if model == "MiniMax-H3":
            st.info(tr("Infistar MiniMax Landscape Help"))
    return model


def render_hiapi_model_selector(*, tr):
    configured = hiapi_video.configured_model(config.snapshot_config_with_pending(config.app))
    options = list(hiapi_video.MODELS)
    if configured not in options:
        options.append(configured)
        st.error(tr("Unsupported HiAPI text-to-video model"))
    key = "hiapi_video_model_select"
    model = stable_selectbox(
        tr("HiAPI Video Model"), options=options, default_value=configured, key=key,
        format_func=lambda value: hiapi_video.MODELS[value].label if value in hiapi_video.MODELS else value,
        on_change=save_setting_from_widget,
        args=("app", "hiapi_video_model", localized_widget_key(key), str),
    )
    _set_runtime_config("app", "hiapi_video_model", model)
    profile = hiapi_video.MODELS.get(model, hiapi_video.MODELS[hiapi_video.DEFAULT_MODEL])
    st.caption(tr("HiAPI Video Specification").format(
        seconds=profile.seconds, resolution=profile.resolution, models_url=hiapi_video.MODELS_URL,
    ))
    return profile


def infistar_charge_scope(signature, params):
    return (signature, params.video_aspect, params.video_clip_duration,
            params.video_count, params.video_clip_speed)


def render_infistar_charge_confirmation(params, *, tr):
    try:
        signature = infistar_video.charge_signature(
            config.snapshot_config_with_pending(config.app)
        )
    except infistar_video.InfistarVideoError as exc:
        st.session_state["infistar_confirm_charge"] = False
        st.session_state.pop("infistar_charge_scope", None)
        st.caption(str(exc))
        return
    scope = infistar_charge_scope(signature, params)
    if st.session_state.get("infistar_charge_scope") != scope:
        st.session_state["infistar_confirm_charge"] = False
        st.session_state["infistar_charge_scope"] = scope
    st.warning(tr("Infistar Video Billing Notice"))
    st.checkbox(tr("Confirm Infistar Charge"), key="infistar_confirm_charge")


def hiapi_charge_scope(settings, params):
    return (settings.charge_signature(), params.video_aspect, params.video_clip_duration,
            params.video_count, params.video_clip_speed)


def render_hiapi_charge_confirmation(params, *, tr):
    try:
        settings = hiapi_video.video_settings(config.snapshot_config_with_pending(config.app))
    except hiapi_video.HiAPIVideoError as exc:
        st.session_state["hiapi_confirm_charge"] = False
        st.caption(tr(str(exc)))
        return
    scope = hiapi_charge_scope(settings, params)
    if st.session_state.get("hiapi_charge_scope") != scope:
        st.session_state["hiapi_confirm_charge"] = False
        st.session_state["hiapi_charge_scope"] = scope
    st.checkbox(tr("Confirm HiAPI Charge"), key="hiapi_confirm_charge")


def render_modelflare_model_selector(*, tr):
    snapshot = config.snapshot_config_with_pending(config.app)
    configured = modelflare_video.configured_model(snapshot)
    options = list(modelflare_video.MODELS)
    if configured not in options:
        options.append(configured)
    key = "modelflare_video_model_select"
    widget_key = localized_widget_key(key)
    # 配置变动时同步显示，只有用户操作下拉框才保存新模型。
    if st.session_state.get(widget_key) != configured:
        st.session_state[widget_key] = configured
    selected_model = stable_selectbox(
        tr("Modelflare Video Model"), options=options, default_value=configured, key=key,
        format_func=lambda model: (
            modelflare_video.MODELS[model].label if model in modelflare_video.MODELS else model
        ),
        on_change=save_setting_from_widget,
        args=("app", "modelflare_video_model", widget_key, str),
    )
    profile = modelflare_video.MODELS.get(selected_model)
    if profile is None:
        return None
    st.caption(tr("Modelflare Video Specification").format(
        seconds=profile.seconds, resolution=profile.resolution, docs_url=modelflare_video.DOCS_URL,
    ))
    return profile


def modelflare_charge_scope(settings, params):
    return (settings.charge_signature(), params.video_aspect, params.video_clip_duration,
            params.video_count, params.video_clip_speed)


def render_modelflare_charge_confirmation(params, *, tr):
    snapshot = config.snapshot_config_with_pending(config.app)
    try:
        settings = modelflare_video.video_settings(snapshot)
    except modelflare_video.ModelflareVideoError as exc:
        st.session_state["modelflare_confirm_charge"] = False
        st.caption(str(exc))
        return
    scope = modelflare_charge_scope(settings, params)
    if st.session_state.get("modelflare_charge_scope") != scope:
        st.session_state["modelflare_confirm_charge"] = False
        st.session_state["modelflare_charge_scope"] = scope
    st.warning(tr("Modelflare Video Billing Notice"))
    st.checkbox(tr("Confirm Modelflare Charge"), key="modelflare_confirm_charge")


def render_ofox_video_settings(params, *, tr):
    """展示预计付费任务数量，并要求用户明确确认 OFox 生成费用。"""
    clip_duration = max(int(params.video_clip_duration or 1), 1)
    video_count = max(int(params.video_count or 1), 1)
    estimated_range = estimate_voiceover_duration_range(
        str(params.video_script or ""), params.voice_rate
    )
    if estimated_range:
        min_clips = max(math.ceil(estimated_range[0] * video_count / clip_duration), 1)
        max_clips = max(
            math.ceil(estimated_range[1] * video_count / clip_duration), min_clips
        )
        st.warning(
            tr("OFox Billing Notice").format(min=min_clips, max=max_clips)
        )
    else:
        st.warning(tr("OFox Billing Notice Without Script"))
    st.checkbox(
        tr("Confirm OFox Charge"),
        key="ofox_confirm_charge",
        help=tr("Confirm OFox Charge Help"),
    )


def render_metaso_minimax_video_settings(params, *, tr):
    """展示预计付费任务数量，并要求用户确认秘塔 MiniMax 生成费用。"""
    clip_duration = max(int(params.video_clip_duration or 1), 1)
    video_count = max(int(params.video_count or 1), 1)
    voice_mode = st.session_state.get(
        localized_widget_key("voice_mode_control"),
        config.ui.get("voice_mode"),
    )
    if voice_mode == VOICE_MODE_UPLOAD:
        # 视频设置渲染在音频设置之前，此时无法可靠读取本轮新上传文件的实际
        # 时长。上传模式不再展示按脚本文字推算的数字，避免用户误以为一个
        # 5 秒音频也会按较长文案创建多个付费任务；运行时仍以文件真实时长为准。
        st.warning(
            tr("Metaso MiniMax Billing Notice Uploaded Audio").format(
                resolution=str(
                    config.app.get(
                        "metaso_minimax_resolution",
                        metaso_minimax.DEFAULT_RESOLUTION,
                    )
                    or metaso_minimax.DEFAULT_RESOLUTION
                ),
                duration=clip_duration,
                count=video_count,
            )
        )
    elif estimated_range := estimate_voiceover_duration_range(
        str(params.video_script or ""), params.voice_rate
    ):
        min_clips = max(math.ceil(estimated_range[0] * video_count / clip_duration), 1)
        max_clips = max(
            math.ceil(estimated_range[1] * video_count / clip_duration), min_clips
        )
        st.warning(
            tr("Metaso MiniMax Billing Notice").format(
                min=min_clips,
                max=max_clips,
                resolution=str(
                    config.app.get(
                        "metaso_minimax_resolution",
                        metaso_minimax.DEFAULT_RESOLUTION,
                    )
                    or metaso_minimax.DEFAULT_RESOLUTION
                ),
            )
        )
    else:
        st.warning(tr("Metaso MiniMax Billing Notice Without Script"))
    st.checkbox(
        tr("Confirm Metaso MiniMax Charge"),
        key="metaso_minimax_confirm_charge",
        help=tr("Confirm Metaso MiniMax Charge Help"),
    )


def render_muapi_video_settings(params, *, tr):
    """Show an estimated MuAPI task count and require explicit billing consent."""
    clip_duration = max(int(params.video_clip_duration or 1), 1)
    video_count = max(int(params.video_count or 1), 1)
    if estimated_range := estimate_voiceover_duration_range(
        str(params.video_script or ""), params.voice_rate
    ):
        min_clips = max(math.ceil(estimated_range[0] * video_count / clip_duration), 1)
        max_clips = max(
            math.ceil(estimated_range[1] * video_count / clip_duration), min_clips
        )
        st.warning(
            tr("MuAPI Billing Notice").format(min=min_clips, max=max_clips)
        )
    else:
        st.warning(tr("MuAPI Billing Notice Without Script"))
    st.checkbox(
        tr("Confirm MuAPI Charge"),
        key="muapi_confirm_charge",
        help=tr("Confirm MuAPI Charge Help"),
    )


def render_useapi_video_settings(params, model, *, tr):
    """Show an estimated clip count and require consent to spend account credits."""
    clip_duration = max(int(params.video_clip_duration or 1), 1)
    video_count = max(int(params.video_count or 1), 1)
    if estimated_range := estimate_voiceover_duration_range(
        str(params.video_script or ""), params.voice_rate
    ):
        min_clips = max(math.ceil(estimated_range[0] * video_count / clip_duration), 1)
        max_clips = max(
            math.ceil(estimated_range[1] * video_count / clip_duration), min_clips
        )
        st.warning(
            tr("useapi.net Billing Notice").format(
                min=min_clips, max=max_clips, model=model
            )
        )
    else:
        st.warning(tr("useapi.net Billing Notice Without Script").format(model=model))
    st.checkbox(
        tr("Confirm useapi.net Charge"),
        key="useapi_confirm_charge",
        help=tr("Confirm useapi.net Charge Help"),
    )
