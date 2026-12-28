"""Video material and rendering selections on the creation screen."""

import streamlit as st

from app.config import config
from app.models.schema import ImageMotion, VideoAspect, VideoConcatMode, VideoFitMode, VideoTransitionMode
from app.providers.material.registry import VIDEO_SOURCE_GROUPS
from app.services import aigei, infistar_video, jalapeno_video, metaso_minimax, modelflare_video, muapi, useapi
from app.services import material_upload as material_upload_service
from app.utils import utils
from webui.components.grouped_select import grouped_selectbox
from webui.core.settings import _delete_runtime_config, _saved_ui_choice, _saved_ui_number, _set_runtime_config
from webui.core.widgets import localized_widget_key, stable_selectbox
from webui.features.generation.loomloom_video import load_loomloom_video_capability, render_loomloom_video_settings
from webui.features.loomloom import effective_loomloom_api_token
from webui.features.material.video_providers import (
    MATERIAL_CHARGE_LABELS,
    render_hiapi_charge_confirmation,
    render_video_model_selector,
    render_infistar_charge_confirmation,
    render_infistar_model_selector,
    render_modelflare_charge_confirmation,
    render_modelflare_model_selector,
    render_imagineart_charge_confirmation,
    render_imagineart_model_selector,
    render_studiorouter_model_selector,
    render_beatapi_model_selector,
    render_apimodels_model_selector,
    render_yir_charge_confirmation,
    render_yir_model_selector,
    render_pixelrouter_model_selector,
    render_martllm_model_selector,
    sync_jalapeno_charge_confirmation,
)
from webui.settings.material import OFOX_REFERRAL_URL
from webui.settings.material_video import useapi_selected_image_model, useapi_selected_model

# “默认”是 WebUI 专用哨兵，不会写入 config.toml，也不会传给 FFmpeg。
# 后端在 video_codec 未配置时继续采用稳定的 libx264；单独保留该哨兵可以区分
# “跟随项目默认策略”和“用户明确固定 libx264”，便于未来安全调整默认策略。
DEFAULT_VIDEO_CODEC_OPTION = "__default__"
LOCAL_MATERIAL_EXTENSIONS = set(material_upload_service.SUPPORTED_MATERIAL_EXTENSIONS)


def sync_script_order_concat_mode():
    """在文案顺序匹配开启时固定使用顺序拼接，并在关闭后恢复原选择。"""
    widget_key = localized_widget_key("video_concat_mode_select")
    previous_key = "video_concat_mode_before_script_order_match"
    match_script_order = bool(st.session_state.get("match_materials_to_script", False))

    if match_script_order:
        current_mode = st.session_state.get(widget_key, VideoConcatMode.random.value)
        if current_mode != VideoConcatMode.sequential.value:
            st.session_state[previous_key] = current_mode
        st.session_state[widget_key] = VideoConcatMode.sequential.value
        return

    previous_mode = st.session_state.pop(previous_key, None)
    if previous_mode in {
        VideoConcatMode.sequential.value,
        VideoConcatMode.random.value,
    }:
        st.session_state[widget_key] = previous_mode


def render_local_material_upload(*, tr):
    # Streamlit 的文件类型校验对扩展名大小写敏感，这里同时放行大小写两种形式。
    local_file_types = sorted(
        extension.removeprefix(".")
        for extension in LOCAL_MATERIAL_EXTENSIONS
    )
    return st.file_uploader(
        tr("Upload Local Files"),
        type=local_file_types
        + [file_type.upper() for file_type in local_file_types],
        accept_multiple_files=True,
        key="local_video_materials_uploader",
    )


def render_video_settings(
    panel, params, *, tr, provider_labels, provider_readiness,
    open_material_settings, generation_is_busy,
):
    """渲染视频设置，预留计费区域供音频参数就绪后填充。"""
    uploaded_files = []
    charge_panel = None
    with panel:
        with st.container(border=True):
            st.write(tr("Video Settings"))
            video_concat_modes = [
                (tr("Sequential"), "sequential"),
                (tr("Random"), "random"),
            ]
            from webui.settings.provider_manager import (
                include_unavailable_provider,
                material_source_statuses,
            )

            source_settings = config.snapshot_config_with_pending(config.app)
            saved_video_source_name = str(source_settings.get("video_source") or "pexels")
            source_labels = provider_labels(source_settings)
            option_statuses, selection_notes = material_source_statuses(
                VIDEO_SOURCE_GROUPS,
                provider_readiness(source_settings),
                tr("Provider Configured"), tr("Provider Configure First"),
            )
            groups = [
                (tr("Stock Video"), VIDEO_SOURCE_GROUPS["stock_video"]),
                (tr("AI Video"), VIDEO_SOURCE_GROUPS["ai_video"]),
                (tr("AI Image"), VIDEO_SOURCE_GROUPS["ai_image"]),
                (tr("Local Material"), VIDEO_SOURCE_GROUPS["local"]),
            ]
            include_unavailable_provider(
                groups, source_labels, selection_notes, saved_video_source_name, tr,
            )
            params.video_source = grouped_selectbox(
                tr("Video Source"),
                groups=groups,
                default_value=saved_video_source_name,
                key=localized_widget_key("video_source_select"),
                format_func=source_labels.get,
                option_statuses=option_statuses,
                settings_label=tr("Configure Material Sources"),
                on_settings=open_material_settings,
                selection_notes=selection_notes,
            )
            _set_runtime_config("app", "video_source", params.video_source)

            if params.video_source == "aigei":
                if utils.has_only_latin_letters(params.video_terms):
                    has_narration = bool(utils.remove_pause_tags(params.video_script))
                    with st.container(
                        horizontal=True, vertical_alignment="center", gap="small"
                    ):
                        st.caption(
                            tr("Aigei Current Keywords Are English"), width="content"
                        )
                        # 下一轮在文案区渲染输入框前更新关键词，避免修改已创建的控件。
                        st.button(
                            tr("Aigei Regenerate Chinese Keywords"),
                            key="aigei_regenerate_chinese_keywords",
                            type="secondary",
                            disabled=not has_narration,
                            help=None if has_narration else tr("Please Enter the Video Subject"),
                            on_click=st.session_state.update,
                            kwargs={"aigei_keywords_pending": True},
                        )
                key = aigei.api_key(config.snapshot_config_with_pending(config.app))
                signature = aigei.key_fingerprint(key)
                if st.session_state.get("aigei_charge_signature") != signature:
                    st.session_state["aigei_confirm_charge"] = False
                    st.session_state["aigei_charge_signature"] = signature
                if key:
                    st.caption(tr("Aigei Billing Notice"))
                    st.checkbox(tr("Confirm Aigei Charge"), key="aigei_confirm_charge")
                else:
                    st.caption(tr("aigei.key_required"))

            loomloom_video_capability = None
            if params.video_source == "loomloom":
                # 尽早读取缓存，使下方画面比例控件直接受当前 Profile 约束。
                # 首次输入 Key 后 Streamlit 会 rerun，此处随即加载一次。
                loomloom_video_capability = load_loomloom_video_capability(
                    effective_loomloom_api_token()
                )

            if params.video_source == "infistar":
                st.caption(tr("Infistar AI Video Help"))
                selected_infistar_model = render_infistar_model_selector(tr=tr)
            if params.video_source == "modelflare":
                modelflare_profile = render_modelflare_model_selector(tr=tr)
            if params.video_source in {"hiapi", "hotapi", "loopling"}:
                video_profile = render_video_model_selector(params.video_source, tr=tr)
            if params.video_source == "yir":
                yir_profile = render_yir_model_selector(tr=tr)
            if params.video_source == "pixelrouter":
                pixelrouter_profile = render_pixelrouter_model_selector(tr=tr)
            if params.video_source == "martllm":
                martllm_profile = render_martllm_model_selector(tr=tr)
            if params.video_source == "imagineart":
                imagineart_profile = render_imagineart_model_selector(tr=tr)
            if params.video_source == "studiorouter":
                studiorouter_profile = render_studiorouter_model_selector(tr=tr)
            if params.video_source == "beatapi":
                beatapi_profile = render_beatapi_model_selector(tr=tr)
            if params.video_source == "apimodels":
                st.caption(tr("APIMODELS AI Video Help"))
                apimodels_profile = render_apimodels_model_selector(tr=tr)
            if params.video_source == "jalapeno":
                st.caption(tr("Jalapeno Cloud Video Help"))
                video_model, _ = jalapeno_video.video_defaults(source_settings)
                st.caption(tr("Jalapeno Cloud Video Specification").format(
                    model=video_model,
                    resolution=str(source_settings.get("jalapeno_video_resolution", "") or jalapeno_video.DEFAULT_RESOLUTION),
                ))
            if params.video_source == "wavespeed":
                st.caption(tr("WaveSpeed AI Video Help"))
            if params.video_source == "volcengine_seedance":
                st.caption(tr("Volcano Engine Seedance Help"))
            if params.video_source == "ofox":
                st.caption(f"[OfoxAI]({OFOX_REFERRAL_URL}) · {tr('OFox AI Video Help')}")
            if params.video_source == "metaso_minimax":
                st.caption(tr("Metaso MiniMax H3 Help"))
            if params.video_source == "muapi":
                st.caption(tr("MuAPI AI Video Help"))
            if params.video_source == "useapi":
                st.caption(tr("useapi.net AI Video Help"))
            if params.video_source == "useapi_image":
                st.caption(tr("useapi.net Nano Banana Images Help"))
            if params.video_source == "clipcloud_image":
                st.caption(tr("ClipCloud AI Images Help"))
            if params.video_source == "local":
                uploaded_files = render_local_material_upload(tr=tr)

            # 文案顺序匹配会从关键词生成到最终合成全程保持叙事顺序，因此开启时
            # 顺序拼接是唯一符合实际执行逻辑的选项。同步控件值可避免界面仍显示
            # “随机拼接”，同时保留用户原选择，关闭后自动恢复。
            sync_script_order_concat_mode()
            selected_concat_mode = stable_selectbox(
                tr("Video Concat Mode"),
                options=[value for _, value in video_concat_modes],
                default_value=_saved_ui_choice(
                    "video_concat_mode",
                    [value for _, value in video_concat_modes],
                    VideoConcatMode.random.value,
                ),
                key="video_concat_mode_select",
                format_func=lambda value: dict(
                    (v, label) for label, v in video_concat_modes
                )[value],
                disabled=bool(st.session_state.get("match_materials_to_script", False)),
            )
            params.video_concat_mode = VideoConcatMode(selected_concat_mode)

            params.match_materials_to_script = st.checkbox(
                tr("Match Materials to Script Order"),
                help=tr("Match Materials to Script Order Help"),
                key="match_materials_to_script",
                on_change=sync_script_order_concat_mode,
            )
            _set_runtime_config(
                "app",
                "match_materials_to_script",
                params.match_materials_to_script,
            )
            # 顺序匹配开启时，sequential 是派生出的强制值，不应覆盖用户在关闭
            # 该功能时选择的拼接偏好；关闭后仍能恢复此前的 random/sequential。
            if not params.match_materials_to_script:
                _set_runtime_config(
                    "ui", "video_concat_mode", params.video_concat_mode.value
                )

            # 视频转场模式
            video_transition_modes = [
                (tr("None"), VideoTransitionMode.none.value),
                (tr("Shuffle"), VideoTransitionMode.shuffle.value),
                (tr("FadeIn"), VideoTransitionMode.fade_in.value),
                (tr("FadeOut"), VideoTransitionMode.fade_out.value),
                (tr("SlideIn"), VideoTransitionMode.slide_in.value),
                (tr("SlideOut"), VideoTransitionMode.slide_out.value),
                (tr("ZoomIn"), VideoTransitionMode.zoom_in.value),
                (tr("ZoomOut"), VideoTransitionMode.zoom_out.value),
            ]
            selected_transition_mode = stable_selectbox(
                tr("Video Transition Mode"),
                options=[value for _, value in video_transition_modes],
                default_value=_saved_ui_choice(
                    "video_transition_mode",
                    [value for _, value in video_transition_modes],
                    VideoTransitionMode.none.value,
                ),
                key="video_transition_mode_select",
                format_func=lambda value: dict(
                    (v, label) for label, v in video_transition_modes
                )[value],
            )
            params.video_transition_mode = VideoTransitionMode(selected_transition_mode)
            _set_runtime_config(
                "ui",
                "video_transition_mode",
                params.video_transition_mode.value,
            )

            video_aspect_ratios = [
                (tr("Portrait"), VideoAspect.portrait.value),
                (tr("Landscape"), VideoAspect.landscape.value),
            ]
            if params.video_source == "hotapi" or (params.video_source == "hiapi" and video_profile.supports_square):
                video_aspect_ratios.append((tr("Square"), VideoAspect.square.value))
            if loomloom_video_capability is not None:
                ratio_labels = {value: label for label, value in video_aspect_ratios}
                video_aspect_ratios = [
                    (ratio_labels[value], value)
                    for value in loomloom_video_capability.aspect_ratios
                ]
            # Coverr 库 99% 是 16:9 横屏,默认竖屏会让画面被大量黑边包围。
            # 用 source-specific widget key 让每个 source 各自记忆 aspect 选择:
            #   - 首次切到 coverr → 默认 Landscape(index=1)
            #   - 其他 source 沿用 Portrait(index=0)
            #   - 用户在某 source 下手动改过 aspect,session_state 会记住,
            #     下次回到同一 source 时尊重用户选择,不会再被强制覆盖。
            default_aspect_index = 1 if params.video_source == "coverr" else 0
            video_aspect_values = [value for _, value in video_aspect_ratios]
            video_aspect_config_key = f"video_aspect_{params.video_source}"
            selected_aspect_ratio = stable_selectbox(
                tr("Video Ratio"),
                options=video_aspect_values,
                default_value=_saved_ui_choice(
                    video_aspect_config_key,
                    video_aspect_values,
                    video_aspect_ratios[default_aspect_index][1],
                ),
                key=f"video_aspect_for_{params.video_source}",
                format_func=lambda value: dict(
                    (v, label) for label, v in video_aspect_ratios
                )[value],
            )
            params.video_aspect = VideoAspect(selected_aspect_ratio)
            _set_runtime_config(
                "ui", video_aspect_config_key, params.video_aspect.value
            )

            video_fit_modes = [
                (tr("Fill and Crop"), VideoFitMode.cover.value),
                (tr("Fit with Black Bars"), VideoFitMode.contain.value),
            ]
            selected_fit_mode = stable_selectbox(
                tr("Video Fit Mode"),
                options=[value for _, value in video_fit_modes],
                default_value=_saved_ui_choice(
                    "video_fit_mode",
                    [value for _, value in video_fit_modes],
                    VideoFitMode.cover.value,
                ),
                key="video_fit_mode_select",
                format_func=lambda value: dict(
                    (v, label) for label, v in video_fit_modes
                )[value],
                help=tr("Video Fit Mode Help"),
            )
            params.video_fit_mode = VideoFitMode(selected_fit_mode)
            _set_runtime_config(
                "ui", "video_fit_mode", params.video_fit_mode.value
            )

            if params.video_source in {
                "local", "openai_image", "codex_image", "useapi_image", "clipcloud_image"
            }:
                image_motion_labels = {
                    ImageMotion.static.value: tr("Static Image"),
                    ImageMotion.zoom.value: tr("Slow Zoom"),
                }
                params.image_motion = ImageMotion(
                    stable_selectbox(
                        tr("Image Motion"),
                        options=list(image_motion_labels),
                        default_value=_saved_ui_choice(
                            "image_motion", list(image_motion_labels), ImageMotion.zoom.value,
                            # 生成任务持锁时，切换语言或素材来源会重建控件；
                            # 此时必须恢复尚未落盘的最新选择，不能写回旧配置值。
                            section=config.snapshot_config_with_pending(config.ui),
                        ),
                        key="image_motion_select",
                        format_func=image_motion_labels.get,
                        help=tr("Image Motion Help"),
                    )
                )
                _set_runtime_config("ui", "image_motion", params.image_motion.value)

            # MiniMax H3 的远端时长范围是 4～15 秒。选择秘塔时使用完整能力
            # 范围，既避免 2/3 秒被按 4 秒计费，也让 WebUI 与 CLI、服务层一致。
            if params.video_source == "infistar":
                # 每种模型先提供实测的固定规格；不把被 API 拒绝的时长发往付费接口。
                video_clip_durations = [infistar_video.MODELS.get(selected_infistar_model, {"seconds": 5})["seconds"]]
            elif params.video_source == "modelflare":
                default_profile = modelflare_video.MODELS[modelflare_video.DEFAULT_MODEL]
                video_clip_durations = [(modelflare_profile or default_profile).seconds]
            elif params.video_source in {"hiapi", "hotapi", "loopling"}:
                video_clip_durations = [video_profile.seconds]
            elif params.video_source == "yir":
                video_clip_durations = [yir_profile.seconds]
            elif params.video_source == "pixelrouter":
                video_clip_durations = [pixelrouter_profile.seconds]
            elif params.video_source == "martllm":
                video_clip_durations = [martllm_profile.seconds]
            elif params.video_source == "imagineart":
                video_clip_durations = [imagineart_profile.seconds]
            elif params.video_source == "studiorouter":
                video_clip_durations = [studiorouter_profile.seconds]
            elif params.video_source == "beatapi":
                video_clip_durations = [beatapi_profile.seconds]
            elif params.video_source == "apimodels":
                video_clip_durations = [apimodels_profile.seconds]
            elif params.video_source == "metaso_minimax":
                video_clip_durations = list(
                    range(
                        metaso_minimax.DEFAULT_MIN_DURATION_SECONDS,
                        metaso_minimax.DEFAULT_MAX_DURATION_SECONDS + 1,
                    )
                )
            elif params.video_source == "muapi":
                video_clip_durations = list(
                    range(
                        muapi.DEFAULT_MIN_DURATION_SECONDS,
                        muapi.DEFAULT_MAX_DURATION_SECONDS + 1,
                    )
                )
            elif params.video_source == "useapi":
                # Each model has its own lengths; Veo is generated at 8 seconds
                # and trimmed, so shorter clips are offered for it as well.
                video_clip_durations = useapi.clip_duration_options(
                    useapi_selected_model()
                )
            else:
                video_clip_durations = [2, 3, 4, 5, 6, 7, 8, 9, 10]
            params.video_clip_duration = stable_selectbox(
                tr("Clip Duration"),
                options=video_clip_durations,
                default_value=_saved_ui_choice(
                    "video_clip_duration",
                    video_clip_durations,
                    5
                    if params.video_source in {"metaso_minimax", "muapi", "useapi"}
                    else 3,
                ),
                key="video_clip_duration_select",
                help=tr("Clip Duration Help"),
            )
            _set_runtime_config(
                "ui", "video_clip_duration", params.video_clip_duration
            )
            clip_speed_key = localized_widget_key("video_clip_speed_slider")
            # session_state 可能来自旧任务、API 参数或旧版页面状态。控件创建前
            # 统一归一化，既保留合法选择，也确保 slider 始终收到 0.5～2.0
            # 范围内的有限浮点数。
            st.session_state[clip_speed_key] = utils.normalize_clip_speed(
                st.session_state.get(
                    clip_speed_key,
                    _saved_ui_number("video_clip_speed", 1.0, 0.5, 2.0),
                )
            )
            params.video_clip_speed = st.slider(
                tr("Clip Speed"),
                min_value=0.5,
                max_value=2.0,
                step=0.05,
                format="%.2fx",
                key=clip_speed_key,
                help=tr("Clip Speed Help"),
            )
            _set_runtime_config("ui", "video_clip_speed", params.video_clip_speed)
            video_count_options = [1, 2, 3, 4, 5]
            params.video_count = stable_selectbox(
                tr("Number of Videos Generated Simultaneously"),
                options=video_count_options,
                default_value=_saved_ui_choice(
                    "video_count", video_count_options, 1
                ),
                key="video_count_select",
            )
            _set_runtime_config("ui", "video_count", params.video_count)

            video_codec_options = [
                (tr("Default Video Encoder"), DEFAULT_VIDEO_CODEC_OPTION),
                ("libx264 (CPU)", "libx264"),
                ("NVIDIA NVENC (h264_nvenc)", "h264_nvenc"),
                ("AMD AMF (h264_amf)", "h264_amf"),
                ("Intel QSV (h264_qsv)", "h264_qsv"),
                ("Windows MediaFoundation (h264_mf)", "h264_mf"),
                ("macOS VideoToolbox (h264_videotoolbox)", "h264_videotoolbox"),
            ]
            saved_video_codec = config.app.get(
                "video_codec", DEFAULT_VIDEO_CODEC_OPTION
            )
            saved_video_codec_values = [item[1] for item in video_codec_options]
            if saved_video_codec not in saved_video_codec_values:
                # 旧版本或手工配置可能留下无效值。UI 回到“默认”而不是替用户
                # 固定某个编码器，后端仍会按稳定策略解析为 libx264。
                saved_video_codec = DEFAULT_VIDEO_CODEC_OPTION
            selected_video_codec = stable_selectbox(
                tr("Video Encoder"),
                options=saved_video_codec_values,
                default_value=saved_video_codec,
                key="video_encoder_select",
                format_func=lambda value: dict(
                    (v, label) for label, v in video_codec_options
                )[value],
                help=tr("Video Encoder Help"),
            )
            if selected_video_codec == DEFAULT_VIDEO_CODEC_OPTION:
                # 默认模式不持久化具体编码器，让配置表达“跟随项目默认值”。
                _delete_runtime_config("app", "video_codec")
            else:
                _set_runtime_config("app", "video_codec", selected_video_codec)

            concurrency_options = [1, 2, 4, 6, 8]
            if params.video_source in VIDEO_SOURCE_GROUPS["stock_video"]:
                help_key = (
                    "Aigei Material Concurrency Help"
                    if params.video_source == "aigei"
                    else "Material Concurrency Help"
                )
                selected_material_concurrency = stable_selectbox(
                    tr("Material Concurrency"),
                    options=concurrency_options,
                    default_value=_saved_ui_choice(
                        "material_concurrency", concurrency_options, 1, config.app
                    ),
                    key="material_concurrency_select",
                    help=tr(help_key),
                )
                _set_runtime_config(
                    "app", "material_concurrency", selected_material_concurrency
                )

            selected_clip_concurrency = stable_selectbox(
                tr("Clip Rendering Concurrency"),
                options=concurrency_options,
                default_value=_saved_ui_choice(
                    "video_clip_concurrency", concurrency_options, 1, config.app
                ),
                key="clip_rendering_concurrency_select",
                help=tr("Clip Rendering Concurrency Help"),
            )
            _set_runtime_config(
                "app", "video_clip_concurrency", selected_clip_concurrency
            )

            if params.video_source == "loomloom":
                render_loomloom_video_settings(
                    params, tr=tr,
                    generation_is_busy=generation_is_busy,
                )

            if params.video_source == "infistar":
                render_infistar_charge_confirmation(params, tr=tr)
            if params.video_source == "jalapeno":
                sync_jalapeno_charge_confirmation(params)
                notice = tr("Jalapeno Cloud Video Billing Notice")
                minimum, _ = jalapeno_video.duration_bounds(video_model)
                if params.video_clip_duration < minimum:
                    notice += "\n\n" + tr("Jalapeno Cloud Minimum Clip Duration").format(
                        seconds=minimum, clip=params.video_clip_duration
                    )
                st.warning(notice)
                st.checkbox(tr("Confirm Jalapeno Cloud Charge"), key="jalapeno_confirm_charge")
            if params.video_source == "modelflare":
                render_modelflare_charge_confirmation(params, tr=tr)
            if params.video_source == "hiapi":
                render_hiapi_charge_confirmation(params, tr=tr)
            if params.video_source == "yir":
                render_yir_charge_confirmation(params, tr=tr)
            if params.video_source in {"hotapi", "pixelrouter"}:
                charge_panel = st.container()
            if params.video_source == "martllm":
                charge_panel = st.container()
            if params.video_source == "imagineart":
                render_imagineart_charge_confirmation(params, tr=tr)
            if params.video_source == "studiorouter":
                charge_panel = st.container()
            if params.video_source == "beatapi":
                charge_panel = st.container()
            if params.video_source == "apimodels":
                charge_panel = st.container()
            if params.video_source in MATERIAL_CHARGE_LABELS and (
                params.video_source != "useapi_image"
                or useapi.image_spends_credits(useapi_selected_image_model())
            ):
                charge_panel = st.container()
    return uploaded_files, charge_panel
