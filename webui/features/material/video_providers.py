"""Creation-time video model options, estimates, and charge confirmation scopes."""

import hashlib
import json

import streamlit as st

from app.config import config
from app.providers.tts.registry import TTS_PROVIDERS
from app.services import (
    apimodels_video, beatapi_video, hiapi_video, hotapi_video, imagineart_video, infistar_video, jalapeno_video, loopling_video, material_billing,
    metaso_minimax, modelflare_video, pixelrouter_video, martllm_video, studiorouter_video, useapi, voice, yir_video,
)
from app.utils import utils
from webui.core.settings import _set_runtime_config
from webui.core.widgets import localized_widget_key, save_setting_from_widget, stable_selectbox
from webui.features.audio import VOICE_MODE_NONE, VOICE_MODE_UPLOAD
from webui.features.audio.duration import estimate_voiceover_duration_range
from webui.features.material.clipcloud_price import (
    clipcloud_price_got_worse, remember_clipcloud_price, render_clipcloud_price,
)
from webui.settings.material_video import useapi_model_label, useapi_selected_image_model, useapi_selected_model


MATERIAL_CHARGE_LABELS = {
    "wavespeed": "WaveSpeed",
    "volcengine_seedance": "Volcano Engine Seedance",
    "ofox": "OFox",
    "metaso_minimax": "Metaso MiniMax",
    "muapi": "MuAPI",
    "useapi": "useapi.net",
    "useapi_image": "useapi.net",
    "clipcloud_image": "ClipCloud",
    "loopling": "loopling",
}


def material_charge_key(source):
    return f"{'useapi' if source == 'useapi_image' else source}_confirm_charge"


def material_charge_scope(signature, params, voice_mode, uploaded_audio_id):
    """影响预计段数的输入变化后，需要重新确认费用。"""
    return (
        signature, params.video_aspect, params.video_clip_duration, params.video_count,
        utils.normalize_clip_speed(params.video_clip_speed), params.video_subject,
        params.video_script, str(params.video_terms), voice_mode, params.voice_name,
        params.voice_rate, uploaded_audio_id, params.match_materials_to_script,
    )


def estimate_paid_material_count(params, voice_mode, settings):
    script = (params.video_script or "").strip()
    if not script or voice_mode == VOICE_MODE_UPLOAD:
        return None
    if voice_mode == VOICE_MODE_NONE:
        seconds = voice.estimate_no_voice_duration(utils.remove_pause_tags(utils.remove_emoji(script)))
        duration_range = seconds, seconds
    else:
        voice_rate = params.voice_rate
        tts_provider = TTS_PROVIDERS.get(voice.infer_tts_provider(params.voice_name))
        if tts_provider and tts_provider.speed_help:
            # 切换到不支持调速的供应商时，配音面板保留先前的语速选项。
            voice_rate = 1.0
        duration_range = estimate_voiceover_duration_range(
            script, voice_rate, params.voice_name
        )
        if not duration_range:
            return None

    clip_duration = params.video_clip_duration
    try:
        source_duration = material_billing.planned_source_duration(
            params.video_source, clip_duration, settings,
        )
    except useapi.UseAPIError:
        return None
    covered = utils.clip_playback_duration(
        source_duration, clip_duration, utils.normalize_clip_speed(params.video_clip_speed),
    )
    low, high = duration_range
    counts = (
        material_billing.required_clip_count(low * params.video_count, covered),
        material_billing.required_clip_count(high * params.video_count, covered),
    )
    if params.video_source == "hotapi" and params.video_terms:
        # 整个批次共享一组素材，每条手填提示词最多下单一次，剩余时长复用素材。
        terms = params.video_terms
        if isinstance(terms, str):
            terms = utils.split_comma_separated_terms(terms)
        limit = sum(1 for term in terms if term.strip())
        return min(counts[0], limit), min(counts[1], limit)
    return counts


def render_estimated_material_charge(params, voice_mode, uploaded_audio, *, tr):
    if params.video_source == "hotapi":
        return render_hotapi_charge_confirmation(params, voice_mode, uploaded_audio, tr=tr)
    if params.video_source == "pixelrouter":
        return render_pixelrouter_charge_confirmation(params, voice_mode, uploaded_audio, tr=tr)
    if params.video_source == "martllm":
        return render_martllm_charge_confirmation(params, voice_mode, uploaded_audio, tr=tr)
    if params.video_source == "studiorouter":
        return render_studiorouter_charge_confirmation(params, voice_mode, uploaded_audio, tr=tr)
    if params.video_source == "beatapi":
        return render_beatapi_charge_confirmation(params, voice_mode, uploaded_audio, tr=tr)
    if params.video_source == "apimodels":
        return render_apimodels_charge_confirmation(params, voice_mode, uploaded_audio, tr=tr)
    source = params.video_source
    settings = config.snapshot_config_with_pending(config.app)
    label = MATERIAL_CHARGE_LABELS[source]
    values = {}
    if source == "metaso_minimax":
        values["resolution"] = settings.get("metaso_minimax_resolution") or metaso_minimax.DEFAULT_RESOLUTION
    elif source == "useapi":
        values["model"] = useapi_model_label(useapi_selected_model(settings), tr=tr)
    elif source == "useapi_image":
        values["model"] = useapi.image_model_label(useapi_selected_image_model(settings))

    counts = estimate_paid_material_count(params, voice_mode, settings)
    if counts:
        minimum, maximum = counts
        st.warning(tr(f"{label} Billing Notice").format(min=minimum, max=maximum, **values))
    elif voice_mode == VOICE_MODE_UPLOAD:
        if source == "metaso_minimax":
            st.warning(tr("Metaso MiniMax Billing Notice Uploaded Audio").format(
                duration=params.video_clip_duration, count=params.video_count, **values,
            ))
        else:
            st.warning(tr("Material Billing Notice Uploaded Audio"))
    else:
        st.warning(tr(f"{label} Billing Notice Without Script").format(**values))
    if source == "clipcloud_image":
        render_clipcloud_price(params, settings, tr=tr)

    key = material_charge_key(source)
    scope_key = f"{key}_scope"
    scope = material_charge_scope(
        material_billing.charge_signature(source, settings), params, voice_mode,
        getattr(uploaded_audio, "file_id", None),
    )
    if st.session_state.get(scope_key) != scope:
        st.session_state[key] = False
        st.session_state[scope_key] = scope
        if source == "clipcloud_image":
            remember_clipcloud_price(key)
    options = {}
    if source == "clipcloud_image":
        options = {"on_change": remember_clipcloud_price, "args": (key,)}
        if clipcloud_price_got_worse():
            st.session_state[key] = False
            st.warning(tr("ClipCloud Price Changed"))
    st.checkbox(
        tr(f"Confirm {label} Charge"), key=key, help=tr(f"Confirm {label} Charge Help"), **options,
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
        utils.normalize_clip_speed(params.video_clip_speed),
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


def render_video_model_selector(source, *, tr):
    service, label = {
        "hiapi": (hiapi_video, "HiAPI"),
        "hotapi": (hotapi_video, "HotAPI"),
        "loopling": (loopling_video, "loopling"),
    }[source]
    config_key = f"{source}_video_model"
    configured = service.configured_model(config.snapshot_config_with_pending(config.app))
    options = list(service.MODELS)
    if configured not in options:
        options.append(configured)
        st.error(tr(f"Unsupported {label} text-to-video model"))
    key = f"{config_key}_select"
    model = stable_selectbox(
        tr(f"{label} Video Model"), options=options, default_value=configured, key=key,
        format_func=lambda value: service.MODELS[value].label if value in service.MODELS else value,
        on_change=save_setting_from_widget,
        args=("app", config_key, localized_widget_key(key), str),
    )
    _set_runtime_config("app", config_key, model)
    profile = service.MODELS.get(model, service.MODELS[service.DEFAULT_MODEL])
    st.caption(tr(f"{label} Video Specification").format(
        seconds=profile.seconds, resolution=profile.resolution, models_url=service.MODELS_URL,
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


def render_yir_model_selector(*, tr):
    configured = yir_video.configured_model(config.snapshot_config_with_pending(config.app))
    options = list(yir_video.MODELS)
    if configured not in options:
        options.append(configured)
        st.error(tr("Unsupported Yir text-to-video model"))
    key = "yir_video_model_select"
    model = stable_selectbox(
        tr("Yir Video Model"), options=options, default_value=configured, key=key,
        format_func=lambda value: yir_video.MODELS[value].label if value in yir_video.MODELS else value,
        on_change=save_setting_from_widget,
        args=("app", "yir_video_model", localized_widget_key(key), str),
    )
    _set_runtime_config("app", "yir_video_model", model)
    profile = yir_video.MODELS.get(model, yir_video.MODELS[yir_video.DEFAULT_MODEL])
    st.caption(tr("Yir Video Specification").format(
        seconds=profile.seconds, resolution=profile.resolution, models_url=yir_video.MODELS_URL,
    ))
    return profile


def yir_charge_scope(settings, params):
    return (settings.charge_signature(), params.video_aspect, params.video_clip_duration,
            params.video_count, params.video_clip_speed)


def render_yir_charge_confirmation(params, *, tr):
    try:
        settings = yir_video.video_settings(config.snapshot_config_with_pending(config.app))
    except yir_video.YirVideoError as exc:
        st.session_state["yir_confirm_charge"] = False
        st.caption(tr(str(exc)))
        return
    scope = yir_charge_scope(settings, params)
    if st.session_state.get("yir_charge_scope") != scope:
        st.session_state["yir_confirm_charge"] = False
        st.session_state["yir_charge_scope"] = scope
    st.warning(tr("Yir Video Billing Notice"))
    st.checkbox(tr("Confirm Yir Charge"), key="yir_confirm_charge")


def render_pixelrouter_model_selector(*, tr):
    configured = pixelrouter_video.configured_model(config.snapshot_config_with_pending(config.app))
    options = list(pixelrouter_video.MODELS)
    if configured not in options:
        options.append(configured)
        st.error(tr("Unsupported Pixel Router text-to-video model"))
    key = "pixelrouter_video_model_select"
    model = stable_selectbox(
        tr("Pixel Router Video Model"), options=options, default_value=configured, key=key,
        format_func=lambda value: pixelrouter_video.MODELS[value].label if value in pixelrouter_video.MODELS else value,
        on_change=save_setting_from_widget,
        args=("app", "pixelrouter_video_model", localized_widget_key(key), str),
    )
    _set_runtime_config("app", "pixelrouter_video_model", model)
    profile = pixelrouter_video.MODELS.get(model, pixelrouter_video.MODELS[pixelrouter_video.DEFAULT_MODEL])
    st.caption(tr("Pixel Router Video Specification").format(
        seconds=profile.seconds, resolution=profile.resolution, models_url=pixelrouter_video.MODELS_URL,
    ))
    return profile


def render_martllm_model_selector(*, tr):
    settings = config.snapshot_config_with_pending(config.app)
    configured = martllm_video.configured_model(settings)
    options = list(martllm_video.MODELS)
    if configured not in options:
        options.append(configured)
        st.error(tr("Unsupported MartLLM text-to-video model"))
    key = "martllm_video_model_select"
    model = stable_selectbox(
        tr("MartLLM Video Model"), options=options, default_value=configured, key=key,
        format_func=lambda value: martllm_video.MODELS[value].label if value in martllm_video.MODELS else value,
        on_change=save_setting_from_widget,
        args=("app", "martllm_video_model", localized_widget_key(key), str),
    )
    _set_runtime_config("app", "martllm_video_model", model)
    profile = martllm_video.MODELS.get(model, martllm_video.MODELS[martllm_video.DEFAULT_MODEL])
    try:
        max_usd = martllm_video.configured_max_usd(settings)
    except martllm_video.MartLLMVideoError as exc:
        st.error(tr(str(exc)))
        max_usd = martllm_video.DEFAULT_MAX_USD
    st.caption(tr("MartLLM Video Specification").format(
        seconds=profile.seconds, resolution=profile.resolution, max_usd=f"{max_usd:g}",
        models_url=martllm_video.MODELS_URL,
    ))
    return profile


def render_imagineart_model_selector(*, tr):
    configured = imagineart_video.configured_model(config.snapshot_config_with_pending(config.app))
    options = list(imagineart_video.MODELS)
    if configured not in options:
        options.append(configured)
        st.error(tr("Unsupported ImagineArt text-to-video model"))
    key = "imagineart_video_model_select"
    model = stable_selectbox(
        tr("ImagineArt Video Model"), options=options, default_value=configured, key=key,
        format_func=lambda value: imagineart_video.MODELS[value].label if value in imagineart_video.MODELS else value,
        on_change=save_setting_from_widget,
        args=("app", "imagineart_video_model", localized_widget_key(key), str),
    )
    _set_runtime_config("app", "imagineart_video_model", model)
    profile = imagineart_video.MODELS.get(model, imagineart_video.MODELS[imagineart_video.DEFAULT_MODEL])
    st.caption(tr("ImagineArt Video Specification").format(
        seconds=profile.seconds, resolution=profile.resolution or "—",
        models_url=imagineart_video.MODELS_URL,
    ))
    return profile


def imagineart_charge_scope(settings, params):
    return (settings.charge_signature(), params.video_aspect, params.video_clip_duration,
            params.video_count, params.video_clip_speed)


def render_studiorouter_model_selector(*, tr):
    configured = studiorouter_video.configured_model(config.snapshot_config_with_pending(config.app))
    options = list(studiorouter_video.MODELS)
    if configured not in options:
        options.append(configured)
        st.error(tr("Unsupported Studio Router text-to-video model"))
    key = "studiorouter_video_model_select"
    model = stable_selectbox(
        tr("Studio Router Video Model"), options=options, default_value=configured, key=key,
        format_func=lambda value: studiorouter_video.MODELS[value].label if value in studiorouter_video.MODELS else value,
        on_change=save_setting_from_widget,
        args=("app", "studiorouter_video_model", localized_widget_key(key), str),
    )
    _set_runtime_config("app", "studiorouter_video_model", model)
    profile = studiorouter_video.MODELS.get(model, studiorouter_video.MODELS[studiorouter_video.DEFAULT_MODEL])
    st.caption(tr("Studio Router Video Specification").format(
        seconds=profile.seconds, resolution=profile.resolution,
        models_url=studiorouter_video.MODELS_URL,
    ))
    return profile


def render_studiorouter_charge_confirmation(params, voice_mode, uploaded_audio, *, tr):
    try:
        settings = studiorouter_video.video_settings(config.snapshot_config_with_pending(config.app))
    except studiorouter_video.StudioRouterVideoError as exc:
        st.session_state["studiorouter_confirm_charge"] = False
        st.caption(tr(str(exc)))
        return
    scope = material_charge_scope(
        settings.charge_signature(), params, voice_mode, getattr(uploaded_audio, "file_id", None),
    )
    if st.session_state.get("studiorouter_charge_scope") != scope:
        st.session_state["studiorouter_confirm_charge"] = False
        st.session_state["studiorouter_charge_scope"] = scope
    st.warning(tr("Studio Router Video Billing Notice"))
    st.checkbox(tr("Confirm Studio Router Charge"), key="studiorouter_confirm_charge")


def render_apimodels_model_selector(*, tr):
    configured = apimodels_video.configured_model(config.snapshot_config_with_pending(config.app))
    options = list(apimodels_video.MODELS)
    if configured not in options:
        options.append(configured)
        st.error(tr("Unsupported APIMODELS text-to-video model"))
    key = "apimodels_video_model_select"
    model = stable_selectbox(
        tr("APIMODELS Video Model"), options=options, default_value=configured, key=key,
        format_func=lambda value: apimodels_video.MODELS[value].label if value in apimodels_video.MODELS else value,
        on_change=save_setting_from_widget,
        args=("app", "apimodels_video_model", localized_widget_key(key), str),
    )
    _set_runtime_config("app", "apimodels_video_model", model)
    profile = apimodels_video.MODELS.get(model, apimodels_video.MODELS[apimodels_video.DEFAULT_MODEL])
    st.caption(tr("APIMODELS Video Specification").format(
        seconds=profile.seconds, resolution=profile.resolution,
        models_url=apimodels_video.MODELS_URL,
    ))
    return profile


def render_apimodels_charge_confirmation(params, voice_mode, uploaded_audio, *, tr):
    try:
        settings = apimodels_video.video_settings(config.snapshot_config_with_pending(config.app))
    except apimodels_video.ApimodelsVideoError as exc:
        st.session_state["apimodels_confirm_charge"] = False
        st.caption(tr(str(exc)))
        return
    scope = material_charge_scope(
        settings.charge_signature(), params, voice_mode, getattr(uploaded_audio, "file_id", None),
    )
    if st.session_state.get("apimodels_charge_scope") != scope:
        st.session_state["apimodels_confirm_charge"] = False
        st.session_state["apimodels_charge_scope"] = scope
    st.warning(tr("APIMODELS Video Billing Notice"))
    st.checkbox(tr("Confirm APIMODELS Charge"), key="apimodels_confirm_charge")


def render_pixelrouter_charge_confirmation(params, voice_mode, uploaded_audio, *, tr):
    try:
        settings = pixelrouter_video.video_settings(config.snapshot_config_with_pending(config.app))
    except pixelrouter_video.PixelRouterVideoError as exc:
        st.session_state["pixelrouter_confirm_charge"] = False
        st.caption(tr(str(exc)))
        return
    scope = material_charge_scope(
        settings.charge_signature(), params, voice_mode, getattr(uploaded_audio, "file_id", None),
    )
    if st.session_state.get("pixelrouter_charge_scope") != scope:
        st.session_state["pixelrouter_confirm_charge"] = False
        st.session_state["pixelrouter_charge_scope"] = scope
    st.warning(tr("Pixel Router Video Billing Notice"))
    st.checkbox(tr("Confirm Pixel Router Charge"), key="pixelrouter_confirm_charge")


def render_hotapi_charge_confirmation(params, voice_mode, uploaded_audio, *, tr):
    snapshot = config.snapshot_config_with_pending(config.app)
    try:
        settings = hotapi_video.video_settings(snapshot)
    except hotapi_video.HotAPIVideoError as exc:
        st.session_state["hotapi_confirm_charge"] = False
        st.caption(tr(str(exc)))
        return
    scope = material_charge_scope(
        settings.charge_signature(), params, voice_mode, getattr(uploaded_audio, "file_id", None),
    )
    if st.session_state.get("hotapi_charge_scope") != scope:
        st.session_state["hotapi_confirm_charge"] = False
        st.session_state["hotapi_charge_scope"] = scope
    counts = estimate_paid_material_count(params, voice_mode, snapshot)
    if counts:
        st.warning(tr("HotAPI Video Billing Estimate").format(min=counts[0], max=counts[1]))
    elif voice_mode == VOICE_MODE_UPLOAD:
        st.warning(tr("Material Billing Notice Uploaded Audio"))
    else:
        st.warning(tr("HotAPI Video Billing Notice"))
    st.checkbox(tr("Confirm HotAPI Charge"), key="hotapi_confirm_charge")


def render_martllm_charge_confirmation(params, voice_mode, uploaded_audio, *, tr):
    try:
        settings = martllm_video.video_settings(config.snapshot_config_with_pending(config.app))
    except martllm_video.MartLLMVideoError as exc:
        st.session_state["martllm_confirm_charge"] = False
        st.caption(tr(str(exc)))
        return
    scope = material_charge_scope(
        settings.charge_signature(), params, voice_mode, getattr(uploaded_audio, "file_id", None),
    )
    if st.session_state.get("martllm_charge_scope") != scope:
        st.session_state["martllm_confirm_charge"] = False
        st.session_state["martllm_charge_scope"] = scope
    st.warning(tr("MartLLM Video Billing Notice").format(max_usd=f"{settings.max_usd:g}"))
    st.checkbox(tr("Confirm MartLLM Charge"), key="martllm_confirm_charge")


def render_imagineart_charge_confirmation(params, *, tr):
    try:
        settings = imagineart_video.video_settings(config.snapshot_config_with_pending(config.app))
    except imagineart_video.ImagineArtVideoError as exc:
        st.session_state["imagineart_confirm_charge"] = False
        st.caption(tr(str(exc)))
        return
    scope = imagineart_charge_scope(settings, params)
    if st.session_state.get("imagineart_charge_scope") != scope:
        st.session_state["imagineart_confirm_charge"] = False
        st.session_state["imagineart_charge_scope"] = scope
    st.warning(tr("ImagineArt Video Billing Notice"))
    st.checkbox(tr("Confirm ImagineArt Charge"), key="imagineart_confirm_charge")


def render_beatapi_model_selector(*, tr):
    configured = beatapi_video.configured_model(config.snapshot_config_with_pending(config.app))
    options = list(beatapi_video.MODELS)
    if configured not in options:
        options.append(configured)
        st.error(tr("Unsupported BeatAPI text-to-video model"))
    key = "beatapi_video_model_select"
    model = stable_selectbox(
        tr("BeatAPI Video Model"), options=options, default_value=configured, key=key,
        format_func=lambda value: beatapi_video.MODELS[value].label if value in beatapi_video.MODELS else value,
        on_change=save_setting_from_widget,
        args=("app", "beatapi_video_model", localized_widget_key(key), str),
    )
    _set_runtime_config("app", "beatapi_video_model", model)
    profile = beatapi_video.MODELS.get(model, beatapi_video.MODELS[beatapi_video.DEFAULT_MODEL])
    st.caption(tr("BeatAPI Video Specification").format(
        seconds=profile.seconds, resolution=profile.resolution or "—",
        models_url=beatapi_video.MODELS_URL,
    ))
    return profile


def render_beatapi_charge_confirmation(params, voice_mode, uploaded_audio, *, tr):
    try:
        settings = beatapi_video.video_settings(config.snapshot_config_with_pending(config.app))
    except beatapi_video.BeatAPIVideoError as exc:
        st.session_state["beatapi_confirm_charge"] = False
        st.caption(tr(str(exc)))
        return
    scope = material_charge_scope(
        settings.charge_signature(), params, voice_mode, getattr(uploaded_audio, "file_id", None),
    )
    if st.session_state.get("beatapi_charge_scope") != scope:
        st.session_state["beatapi_confirm_charge"] = False
        st.session_state["beatapi_charge_scope"] = scope
    st.warning(tr("BeatAPI Video Billing Notice"))
    st.checkbox(tr("Confirm BeatAPI Charge"), key="beatapi_confirm_charge")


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
