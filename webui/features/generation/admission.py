"""Check generation prerequisites and bind paid provider inputs before staging."""

import streamlit as st

from app.config import config
from app.providers.material import image
from app.providers.material.common import normalize_api_keys
from app.providers.material.registry import VIDEO_SOURCE_GROUPS
from app.services import (
    aigei, beatapi_video, hiapi_video, hotapi_video, imagineart_video, infistar_video, jalapeno_video, loomloom, loopling_video,
    material_billing, metaso_minimax, modelflare_video, pixelrouter_video, martllm_video, muapi, ofox, useapi,
    studiorouter_video, apimodels_video, volcengine_seedance, voice, yir_video,
)
from app.services import bgm as bgm_service, elevenlabs_music as elevenlabs_music_service, sonilo as sonilo_service
from app.services import useapi_audio, useapi_audio_billing, useapi_music as useapi_music_service
from app.services import clipcloud
from webui.features.audio import VOICE_MODE_TTS, VOICE_MODE_UPLOAD
from webui.features.audio.useapi_charge import (
    MUSIC_CHARGE_KEY, VOICE_CHARGE_KEY, charge_confirmed, music_charge_scope, voice_charge_scope,
)
from webui.features.audio.voxcpm_panel import (
    VOXCPM_REFERENCE_AUDIO_ERROR_SESSION_KEY, get_voxcpm_effective_prompt_audio,
    get_voxcpm_prompt_text, get_voxcpm_prompt_validation_error, get_voxcpm_reference_audio,
)
from webui.features.generation.loomloom_video import create_loomloom_video_backend, current_loomloom_video_quote_context
from webui.features.material.clipcloud_price import clipcloud_price_got_worse
from webui.features.material.video_providers import (
    MATERIAL_CHARGE_LABELS, hiapi_charge_scope, imagineart_charge_scope,
    infistar_charge_scope, jalapeno_charge_signature, material_charge_key, material_charge_scope,
    modelflare_charge_scope, yir_charge_scope,
)


class GenerationAdmissionError(ValueError):
    """A user-facing rejection; no generation task may be submitted."""


def prepare_generation_inputs(
    params, voice_mode, *, has_local_materials, has_custom_audio,
    unmet_restore_requirements, tr, uploaded_audio_id=None,
):
    """Return the worker's provider-specific inputs only after validation."""
    if not params.video_subject and not params.video_script:
        raise GenerationAdmissionError(tr("Video Script and Subject Cannot Both Be Empty"))

    if voice_mode == VOICE_MODE_TTS and not params.voice_name:
        raise GenerationAdmissionError(tr("No Voice Selected"))

    voxcpm_reference_audio = None
    voxcpm_prompt_audio = None
    voxcpm_prompt_text = ""
    if voice.is_voxcpm_voice(params.voice_name or ""):
        reference_audio_error = st.session_state.get(
            VOXCPM_REFERENCE_AUDIO_ERROR_SESSION_KEY
        )
        if reference_audio_error:
            raise GenerationAdmissionError(
                tr("VoxCPM Reference Audio Invalid").format(
                    error=reference_audio_error
                )
            )
        voxcpm_reference_audio = get_voxcpm_reference_audio()
        prompt_validation_error = get_voxcpm_prompt_validation_error(tr=tr)
        if prompt_validation_error:
            raise GenerationAdmissionError(
                tr("VoxCPM Prompt Invalid").format(
                    error=prompt_validation_error
                )
            )
        voxcpm_prompt_audio = get_voxcpm_effective_prompt_audio()
        voxcpm_prompt_text = get_voxcpm_prompt_text()

    if not any(params.video_source in sources for sources in VIDEO_SOURCE_GROUPS.values()):
        raise GenerationAdmissionError(tr("Please Select a Valid Video Source"))

    if params.video_source == "pexels" and not config.app.get(
        "pexels_api_keys", ""
    ):
        raise GenerationAdmissionError(tr("Please Enter the Pexels API Key"))

    if params.video_source == "pixabay" and not config.app.get(
        "pixabay_api_keys", ""
    ):
        raise GenerationAdmissionError(tr("Please Enter the Pixabay API Key"))

    if params.video_source == "coverr" and not config.app.get(
        "coverr_api_keys", ""
    ):
        raise GenerationAdmissionError(tr("Please Enter the Coverr API Key"))

    aigei_charge_signature = None
    if params.video_source == "aigei":
        key = aigei.api_key(config.snapshot_config_with_pending(config.app))
        if not key:
            raise GenerationAdmissionError(tr("aigei.key_required"))
        aigei_charge_signature = aigei.key_fingerprint(key)
        if (
            not st.session_state.get("aigei_confirm_charge", False)
            or st.session_state.get("aigei_charge_signature") != aigei_charge_signature
        ):
            raise GenerationAdmissionError(tr("Confirm Aigei Charge Required"))

    if params.video_source == "wavespeed" and not normalize_api_keys(
        config.snapshot_config_with_pending(config.app).get("wavespeed_api_keys")
    ):
        raise GenerationAdmissionError(tr("Please Enter the WaveSpeed API Key"))

    if params.video_source == "volcengine_seedance" and not (
        volcengine_seedance.is_enabled(
            config.snapshot_config_with_pending(config.app)
        )
    ):
        raise GenerationAdmissionError(tr("Please Enter the Volcano Engine Ark API Key"))

    if params.video_source == "jalapeno":
        try:
            snapshot = config.snapshot_config_with_pending(config.app)
            jalapeno_video_endpoint = jalapeno_video.endpoint(snapshot)
            if (not st.session_state.get("jalapeno_confirm_charge", False)
                    or jalapeno_charge_signature(params, snapshot)
                    != st.session_state.get("jalapeno_charge_signature")):
                raise jalapeno_video.JalapenoVideoError(tr("Confirm Jalapeno Cloud Charge Required"))
        except jalapeno_video.JalapenoVideoError as exc:
            raise GenerationAdmissionError(str(exc))

    infistar_charge_signature = None
    if params.video_source == "infistar":
        try:
            snapshot = config.snapshot_config_with_pending(config.app)
            if not infistar_video.is_enabled(snapshot):
                raise infistar_video.InfistarVideoError(tr("Please Enter the Infistar API Key"))
            signature = infistar_video.charge_signature(snapshot)
            if (not st.session_state.get("infistar_confirm_charge", False)
                    or st.session_state.get("infistar_charge_scope")
                    != infistar_charge_scope(signature, params)):
                raise infistar_video.InfistarVideoError(tr("Confirm Infistar Charge Required"))
            infistar_charge_signature = signature
        except infistar_video.InfistarVideoError as exc:
            raise GenerationAdmissionError(str(exc))

    hiapi_video_settings = None
    if params.video_source == "hiapi":
        try:
            snapshot = config.snapshot_config_with_pending(config.app)
            hiapi_video_settings = hiapi_video.video_settings(snapshot)
            hiapi_video.validate_aspect(hiapi_video_settings.model, params.video_aspect)
            if (not st.session_state.get("hiapi_confirm_charge", False)
                    or st.session_state.get("hiapi_charge_scope")
                    != hiapi_charge_scope(hiapi_video_settings, params)):
                raise hiapi_video.HiAPIVideoError("Confirm HiAPI Charge Required")
        except hiapi_video.HiAPIVideoError as exc:
            raise GenerationAdmissionError(tr(str(exc)))

    hotapi_video_settings = None
    if params.video_source == "hotapi":
        try:
            snapshot = config.snapshot_config_with_pending(config.app)
            hotapi_video_settings = hotapi_video.video_settings(snapshot)
            hotapi_video.validate_aspect(params.video_aspect)
            scope = material_charge_scope(
                hotapi_video_settings.charge_signature(), params, voice_mode, uploaded_audio_id,
            )
            if (not st.session_state.get("hotapi_confirm_charge", False)
                    or st.session_state.get("hotapi_charge_scope") != scope):
                raise hotapi_video.HotAPIVideoError("Confirm HotAPI Charge Required")
        except hotapi_video.HotAPIVideoError as exc:
            raise GenerationAdmissionError(tr(str(exc)))

    yir_charge_signature = None
    if params.video_source == "yir":
        try:
            settings = yir_video.video_settings(config.snapshot_config_with_pending(config.app))
            if (not st.session_state.get("yir_confirm_charge", False)
                    or st.session_state.get("yir_charge_scope")
                    != yir_charge_scope(settings, params)):
                raise yir_video.YirVideoError("Confirm Yir Charge Required")
            yir_charge_signature = settings.charge_signature()
        except yir_video.YirVideoError as exc:
            raise GenerationAdmissionError(tr(str(exc)))
    pixelrouter_charge_signature = None
    if params.video_source == "pixelrouter":
        try:
            settings = pixelrouter_video.video_settings(config.snapshot_config_with_pending(config.app))
            if (not st.session_state.get("pixelrouter_confirm_charge", False)
                    or st.session_state.get("pixelrouter_charge_scope")
                    != material_charge_scope(settings.charge_signature(), params, voice_mode, uploaded_audio_id)):
                raise pixelrouter_video.PixelRouterVideoError("Confirm Pixel Router Charge Required")
            pixelrouter_charge_signature = settings.charge_signature()
        except pixelrouter_video.PixelRouterVideoError as exc:
            raise GenerationAdmissionError(tr(str(exc)))
    martllm_charge_signature = None
    if params.video_source == "martllm":
        try:
            settings = martllm_video.video_settings(config.snapshot_config_with_pending(config.app))
            if (not st.session_state.get("martllm_confirm_charge", False)
                    or st.session_state.get("martllm_charge_scope")
                    != material_charge_scope(settings.charge_signature(), params, voice_mode, uploaded_audio_id)):
                raise martllm_video.MartLLMVideoError("Confirm MartLLM Charge Required")
            martllm_charge_signature = settings.charge_signature()
        except martllm_video.MartLLMVideoError as exc:
            raise GenerationAdmissionError(tr(str(exc)))

    imagineart_charge_signature = None
    if params.video_source == "imagineart":
        try:
            settings = imagineart_video.video_settings(
                config.snapshot_config_with_pending(config.app)
            )
            if (not st.session_state.get("imagineart_confirm_charge", False)
                    or st.session_state.get("imagineart_charge_scope")
                    != imagineart_charge_scope(settings, params)):
                raise imagineart_video.ImagineArtVideoError("Confirm ImagineArt Charge Required")
            imagineart_charge_signature = settings.charge_signature()
        except imagineart_video.ImagineArtVideoError as exc:
            raise GenerationAdmissionError(tr(str(exc)))

    studiorouter_charge_signature = None
    if params.video_source == "studiorouter":
        try:
            settings = studiorouter_video.video_settings(
                config.snapshot_config_with_pending(config.app)
            )
            if (not st.session_state.get("studiorouter_confirm_charge", False)
                    or st.session_state.get("studiorouter_charge_scope")
                    != material_charge_scope(settings.charge_signature(), params, voice_mode, uploaded_audio_id)):
                raise studiorouter_video.StudioRouterVideoError("Confirm Studio Router Charge Required")
            studiorouter_charge_signature = settings.charge_signature()
        except studiorouter_video.StudioRouterVideoError as exc:
            raise GenerationAdmissionError(tr(str(exc)))

    beatapi_charge_signature = None
    if params.video_source == "beatapi":
        try:
            settings = beatapi_video.video_settings(
                config.snapshot_config_with_pending(config.app)
            )
            if (not st.session_state.get("beatapi_confirm_charge", False)
                    or st.session_state.get("beatapi_charge_scope")
                    != material_charge_scope(settings.charge_signature(), params, voice_mode, uploaded_audio_id)):
                raise beatapi_video.BeatAPIVideoError("Confirm BeatAPI Charge Required")
            beatapi_charge_signature = settings.charge_signature()
        except beatapi_video.BeatAPIVideoError as exc:
            raise GenerationAdmissionError(tr(str(exc)))

    apimodels_charge_signature = None
    if params.video_source == "apimodels":
        try:
            settings = apimodels_video.video_settings(
                config.snapshot_config_with_pending(config.app)
            )
            if (not st.session_state.get("apimodels_confirm_charge", False)
                    or st.session_state.get("apimodels_charge_scope")
                    != material_charge_scope(settings.charge_signature(), params, voice_mode, uploaded_audio_id)):
                raise apimodels_video.ApimodelsVideoError("Confirm APIMODELS Charge Required")
            apimodels_charge_signature = settings.charge_signature()
        except apimodels_video.ApimodelsVideoError as exc:
            raise GenerationAdmissionError(tr(str(exc)))

    modelflare_charge_signature = None
    if params.video_source == "modelflare":
        snapshot = config.snapshot_config_with_pending(config.app)
        try:
            settings = modelflare_video.video_settings(snapshot)
            if (not st.session_state.get("modelflare_confirm_charge", False)
                    or st.session_state.get("modelflare_charge_scope")
                    != modelflare_charge_scope(settings, params)):
                raise modelflare_video.ModelflareVideoError(tr("Confirm Modelflare Charge Required"))
            modelflare_charge_signature = settings.charge_signature()
        except modelflare_video.ModelflareVideoError as exc:
            raise GenerationAdmissionError(str(exc))

    if params.video_source == "ofox" and not (
        ofox.is_enabled(config.snapshot_config_with_pending(config.app))
    ):
        raise GenerationAdmissionError(tr("Please Enter the OFox API Key"))

    if params.video_source == "metaso_minimax" and not (
        metaso_minimax.is_enabled(
            config.snapshot_config_with_pending(config.app)
        )
    ):
        raise GenerationAdmissionError(tr("Please Enter the Metaso MiniMax API Key"))

    if params.video_source == "muapi" and not (
        muapi.is_enabled(config.snapshot_config_with_pending(config.app))
    ):
        raise GenerationAdmissionError(tr("Please Enter the MuAPI API Key"))

    if params.video_source in {"useapi", "useapi_image"} and not (
        useapi.is_enabled(config.snapshot_config_with_pending(config.app))
    ):
        raise GenerationAdmissionError(tr("Please Enter the useapi.net API Token"))

    if params.video_source == "clipcloud_image" and not (
        clipcloud.is_enabled(config.snapshot_config_with_pending(config.app))
    ):
        raise GenerationAdmissionError(tr("Please Enter a ClipCloud Key"))

    if params.video_source == "loopling":
        try:
            loopling_video.video_settings(config.snapshot_config_with_pending(config.app))
        except loopling_video.LooplingVideoError as exc:
            raise GenerationAdmissionError(tr(str(exc)))

    material_charge_signature = None
    if label := MATERIAL_CHARGE_LABELS.get(params.video_source):
        snapshot = config.snapshot_config_with_pending(config.app)
        # 免费图片同样绑定提交时的模型，排队期间切到付费模型不能沿用这次提交。
        material_charge_signature = material_billing.charge_signature(params.video_source, snapshot)
        if params.video_source != "useapi_image" or useapi.image_requires_confirmation(snapshot):
            if params.video_source == "clipcloud_image" and clipcloud_price_got_worse():
                raise GenerationAdmissionError(tr("ClipCloud Price Changed"))
            key = material_charge_key(params.video_source)
            scope = material_charge_scope(
                material_charge_signature, params, voice_mode, uploaded_audio_id,
            )
            if not st.session_state.get(key) or st.session_state.get(f"{key}_scope") != scope:
                raise GenerationAdmissionError(tr(f"Confirm {label} Charge Required"))

    if params.video_source == "codex_image":
        from app.services import codex_image, codex_oauth

        try:
            codex_image.capture_context(
                config.snapshot_config_with_pending(config.app)
            )
        except codex_oauth.CodexError as error:
            raise GenerationAdmissionError(tr(error.key).format(**error.params))

    if params.video_source == "openai_image" and not image.is_openai_image_enabled(
        config.snapshot_config_with_pending(config.app)
    ):
        raise GenerationAdmissionError(tr("Please Configure the OpenAI Image Source"))

    loomloom_video_request = None
    if params.video_source == "loomloom":
        current_batch, current_signature = current_loomloom_video_quote_context(
            params
        )
        quoted_batch = st.session_state.get("loomloom_video_batch")
        quote_result = st.session_state.get("loomloom_video_quote")
        quote_is_current = bool(
            current_batch is not None
            and isinstance(quoted_batch, loomloom.LoomLoomVideoBatch)
            and quote_result is not None
            and st.session_state.get("loomloom_video_input_signature")
            == current_signature
        )
        if not quote_is_current:
            raise GenerationAdmissionError(tr("AI Video Quote Required"))
        if not st.session_state.get("loomloom_video_confirm_charge", False):
            raise GenerationAdmissionError(tr("Confirm AI Video Charge Required"))
        try:
            video_backend = create_loomloom_video_backend()
            loomloom_video_request = loomloom.LoomLoomConfirmedVideoRequest(
                settings=video_backend.settings,
                batch=current_batch,
                listing_version_id=quote_result.listing_version_id,
                client_request_id=st.session_state.get(
                    "loomloom_video_client_request_id", ""
                ),
            )
            loomloom_video_request.validate()
        except (loomloom.LoomLoomError, ValueError) as exc:
            raise GenerationAdmissionError(str(exc))

    if (
        params.bgm_type == "sonilo"
        and bgm_service.should_use_bgm(params.bgm_type, params.bgm_volume)
        and not sonilo_service.is_enabled()
    ):
        raise GenerationAdmissionError(tr("Sonilo API Key Required"))

    if (
        params.bgm_type == "elevenlabs"
        and bgm_service.should_use_bgm(params.bgm_type, params.bgm_volume)
        and not elevenlabs_music_service.is_enabled()
    ):
        raise GenerationAdmissionError(tr("ElevenLabs API Key Required"))

    if (
        params.bgm_type == "useapi"
        and bgm_service.should_use_bgm(params.bgm_type, params.bgm_volume)
        and not useapi_music_service.is_enabled(
            config.snapshot_config_with_pending(config.app)
        )
    ):
        raise GenerationAdmissionError(tr("useapi.net Music Token Required"))

    useapi_audio_charge_signature = None
    if useapi_audio_billing.uses_music(params):
        snapshot = config.snapshot_config_with_pending(config.app)
        try:
            useapi_music_service.model_choice(snapshot)
        except useapi_music_service.UseAPIMusicError:
            raise GenerationAdmissionError(
                tr("useapi.net Music Model Unavailable").format(
                    model=str(snapshot.get("useapi_music_model") or "").strip()
                )
            )
        # The limit follows the selected service and model, so a prompt kept
        # from another selection is refused before anything is requested.
        limit = useapi_music_service.prompt_limit(snapshot)
        if len(str(params.video_music_prompt or "").strip()) > limit:
            raise GenerationAdmissionError(
                tr("useapi.net Music Prompt Too Long").format(limit=limit)
            )
        if useapi_audio_billing.music_requires_confirmation(snapshot) and not charge_confirmed(
            st.session_state, MUSIC_CHARGE_KEY, music_charge_scope(params, snapshot)
        ):
            raise GenerationAdmissionError(tr("Confirm useapi.net Music Charge Required"))
        useapi_audio_charge_signature = useapi_audio_billing.charge_signature(params, snapshot)

    if voice_mode == VOICE_MODE_TTS and useapi_audio_billing.voice_provider(params.voice_name):
        snapshot = config.snapshot_config_with_pending(config.app)
        if not useapi_audio.is_enabled(snapshot):
            raise GenerationAdmissionError(tr("useapi.net Voice Token Required"))
        if useapi_audio_billing.voice_requires_confirmation(
            params.voice_name
        ) and not charge_confirmed(
            st.session_state, VOICE_CHARGE_KEY, voice_charge_scope(params, snapshot)
        ):
            raise GenerationAdmissionError(tr("Confirm useapi.net Voice Charge Required"))
        useapi_audio_charge_signature = useapi_audio_billing.charge_signature(params, snapshot)

    if params.video_source == "local" and not has_local_materials:
        # 本地素材为空时继续执行会先产生 TTS/字幕，最后才在素材预处理阶段失败。
        # 在任务启动前拦截，可以避免无意义的 API 调用和中间文件。
        raise GenerationAdmissionError(tr("Please Upload Local Materials First"))

    if voice_mode == VOICE_MODE_UPLOAD and not has_custom_audio:
        # 上传音频是用户显式选择的配音方式，缺少文件时不能静默退回 TTS。
        # 在任务启动前拦截，避免产生与用户选择不一致的成片。
        raise GenerationAdmissionError(tr("Please Upload Voiceover File First"))

    if "custom_audio" in unmet_restore_requirements:
        # 历史自定义音频不能自动回填。用户尚未重新上传且也没有主动更换音色时，
        # 必须阻止静默退回 TTS，否则重新生成的结果会与原任务语音不一致。
        raise GenerationAdmissionError(tr("Task Restore Custom Audio Warning"))

    return {
        "loomloom_video_request": loomloom_video_request,
        "voxcpm_reference_audio": voxcpm_reference_audio,
        "voxcpm_prompt_audio": voxcpm_prompt_audio,
        "voxcpm_prompt_text": voxcpm_prompt_text,
        **({"material_charge_signature": material_charge_signature}
           if material_charge_signature is not None else {}),
        **({"useapi_audio_charge_signature": useapi_audio_charge_signature}
           if useapi_audio_charge_signature is not None else {}),
        **({"jalapeno_video_endpoint": jalapeno_video_endpoint}
           if params.video_source == "jalapeno" else {}),
        **({"aigei_charge_signature": aigei_charge_signature}
           if aigei_charge_signature is not None else {}),
        **({"infistar_charge_signature": infistar_charge_signature}
           if infistar_charge_signature is not None else {}),
        **({"modelflare_charge_signature": modelflare_charge_signature}
           if modelflare_charge_signature is not None else {}),
        **({"hiapi_video_settings": hiapi_video_settings}
           if hiapi_video_settings is not None else {}),
        **({"hotapi_video_settings": hotapi_video_settings}
           if hotapi_video_settings is not None else {}),
        **({"yir_charge_signature": yir_charge_signature}
           if yir_charge_signature is not None else {}),
        **({"pixelrouter_charge_signature": pixelrouter_charge_signature}
           if pixelrouter_charge_signature is not None else {}),
        **({"martllm_charge_signature": martllm_charge_signature}
           if martllm_charge_signature is not None else {}),
        **({"imagineart_charge_signature": imagineart_charge_signature}
           if imagineart_charge_signature is not None else {}),
        **({"studiorouter_charge_signature": studiorouter_charge_signature}
           if studiorouter_charge_signature is not None else {}),
        **({"beatapi_charge_signature": beatapi_charge_signature}
           if beatapi_charge_signature is not None else {}),
        **({"apimodels_charge_signature": apimodels_charge_signature}
           if apimodels_charge_signature is not None else {}),
    }
