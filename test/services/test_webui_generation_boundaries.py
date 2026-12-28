from io import BytesIO
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from app.models.schema import VideoAspect, VideoParams
from app.services import codex_image, codex_oauth, loomloom
from webui.features.generation import admission, submission
from app.services.webui_task import submit_generation as submit_to_real_worker
from webui.features.audio import useapi_charge
from webui.features.material import video_providers


@pytest.fixture
def settings(monkeypatch):
    values = {}
    monkeypatch.setattr(admission.config, "app", values)
    monkeypatch.setattr(admission.config, "snapshot_config_with_pending", lambda _: dict(values))
    for key in (
        "JALAPENO_VIDEO_API_KEY", "INFISTAR_VIDEO_API_KEY", "HIAPI_VIDEO_API_KEY", "HOTAPI_VIDEO_API_KEY",
        "MODELFLARE_VIDEO_API_KEY", "VOLCENGINE_ARK_API_KEY", "METASO_MINIMAX_API_KEY",
        "MUAPI_API_KEY", "OFOX_API_KEY", "USEAPI_TOKEN", "LOOPLING_API_KEY",
        "BEATAPI_VIDEO_API_KEY", "BEATAPI_API_KEY", "APIMODELS_VIDEO_API_KEY", "APIMODELS_API_KEY",
    ):
        monkeypatch.delenv(key, raising=False)
    state = {}
    monkeypatch.setattr(admission, "st", SimpleNamespace(session_state=state))
    return values, state


def _params(source, **values):
    return VideoParams(video_source=source, video_subject="Synthetic demo", **values)


def _admit(params, mode="none", *, local=False, audio=False, audio_id=None, restore=(), tr=lambda key: key):
    return admission.prepare_generation_inputs(
        params, mode, has_local_materials=local, has_custom_audio=audio,
        unmet_restore_requirements=restore, tr=tr, uploaded_audio_id=audio_id,
    )


def _reject(params, message, *args, **kwargs):
    with pytest.raises(admission.GenerationAdmissionError) as error:
        _admit(params, *args, **kwargs)
    assert str(error.value) == message


@pytest.mark.parametrize(("source", "key", "missing_key", "consent_key", "missing_consent"), [
    ("wavespeed", "wavespeed_api_keys", "Please Enter the WaveSpeed API Key",
     "wavespeed_confirm_charge", "Confirm WaveSpeed Charge Required"),
    ("volcengine_seedance", "volcengine_seedance_api_key", "Please Enter the Volcano Engine Ark API Key",
     "volcengine_seedance_confirm_charge", "Confirm Volcano Engine Seedance Charge Required"),
    ("ofox", "ofox_api_key", "Please Enter the OFox API Key",
     "ofox_confirm_charge", "Confirm OFox Charge Required"),
    ("metaso_minimax", "metaso_minimax_api_key", "Please Enter the Metaso MiniMax API Key",
     "metaso_minimax_confirm_charge", "Confirm Metaso MiniMax Charge Required"),
    ("muapi", "muapi_api_key", "Please Enter the MuAPI API Key",
     "muapi_confirm_charge", "Confirm MuAPI Charge Required"),
    ("useapi", "useapi_api_token", "Please Enter the useapi.net API Token",
     "useapi_confirm_charge", "Confirm useapi.net Charge Required"),
    ("loopling", "loopling_api_key", "loopling video generation requires an API key",
     "loopling_confirm_charge", "Confirm loopling Charge Required"),
])
def test_billable_video_requires_both_credentials_and_consent(
    settings, source, key, missing_key, consent_key, missing_consent,
):
    values, state = settings
    params = _params(source)
    state[consent_key] = True
    _reject(params, missing_key)
    values[key] = "synthetic-token"
    state[consent_key] = False
    _reject(params, missing_consent)
    state[consent_key] = True
    _reject(params, missing_consent)
    signature = admission.material_billing.charge_signature(source, values)
    state[f"{consent_key}_scope"] = video_providers.material_charge_scope(signature, params, "none", None)
    inputs = _admit(params)
    assert inputs["loomloom_video_request"] is None
    assert inputs["material_charge_signature"] == signature
    _reject(params.model_copy(update={"video_clip_speed": 2.0}), missing_consent)
    values[key] = "changed-token"
    _reject(params, missing_consent)


def test_uploaded_narration_change_requires_new_confirmation(settings):
    values, state = settings
    values["wavespeed_api_keys"] = ["synthetic-token"]
    params = _params("wavespeed")
    signature = admission.material_billing.charge_signature("wavespeed", values)
    state["wavespeed_confirm_charge"] = True
    state["wavespeed_confirm_charge_scope"] = video_providers.material_charge_scope(
        signature, params, "upload", "first-file",
    )
    assert _admit(params, "upload", audio=True, audio_id="first-file")["material_charge_signature"] == signature
    _reject(params, "Confirm WaveSpeed Charge Required", "upload", audio=True, audio_id="other-file")


@pytest.mark.parametrize(("source", "speed", "settings", "expected"), [
    ("wavespeed", 1.0, {}, (2, 2)),
    ("wavespeed", 2.0, {}, (4, 4)),
    ("wavespeed", 2.0, {"wavespeed_max_duration": 4}, (5, 5)),
    ("useapi", 2.0, {"useapi_video_model": "veo-3.1-lite"}, (3, 3)),
])
def test_estimated_paid_clip_count_uses_actual_request_length_and_speed(source, speed, settings, expected, monkeypatch):
    monkeypatch.setattr(video_providers, "estimate_voiceover_duration_range", lambda *_: (10, 10))
    params = _params(source, video_script="A synthetic script", video_clip_duration=5, video_clip_speed=speed)
    assert video_providers.estimate_paid_material_count(params, "tts", settings) == expected


def test_paid_estimate_ignores_saved_rate_when_voice_provider_cannot_change_speed(monkeypatch):
    script = "A synthetic script"
    estimate = Mock(return_value=(10, 10))
    monkeypatch.setattr(video_providers, "estimate_voiceover_duration_range", estimate)
    params = _params("wavespeed", video_script=script, voice_name="gemini:Zephyr-Bright", voice_rate=2.0)
    video_providers.estimate_paid_material_count(params, "tts", {})
    estimate.assert_called_once_with(script, 1.0, "gemini:Zephyr-Bright")


def test_paid_estimate_rounds_up_only_for_a_real_coverage_shortfall(monkeypatch):
    monkeypatch.setattr(video_providers, "estimate_voiceover_duration_range", lambda *_: (5, 5.001))
    params = _params("wavespeed", video_script="A synthetic script", video_clip_duration=3, video_clip_speed=1.8)
    assert video_providers.estimate_paid_material_count(params, "tts", {}) == (3, 4)


@pytest.mark.parametrize(("source", "label"), [("pexels", "Pexels"), ("pixabay", "Pixabay"), ("coverr", "Coverr")])
def test_stock_credentials_belong_to_selected_provider(settings, source, label):
    values, _state = settings
    values.update(pexels_api_keys="other", pixabay_api_keys="other", coverr_api_keys="other")
    del values[f"{source}_api_keys"]
    _reject(_params(source), f"Please Enter the {label} API Key")
    values[f"{source}_api_keys"] = "test-token"
    assert _admit(_params(source))["loomloom_video_request"] is None


def test_useapi_image_consent_distinguishes_billable_kling_and_nano_banana(settings):
    values, state = settings
    params = _params("useapi_image")
    _reject(params, "Please Enter the useapi.net API Token")
    values.update(useapi_api_token="fake", useapi_image_model=admission.useapi.DEFAULT_IMAGE_MODEL)
    assert not admission.useapi.image_requires_confirmation(values)
    inputs = _admit(params)
    assert inputs["loomloom_video_request"] is None
    assert inputs["material_charge_signature"] == admission.material_billing.charge_signature("useapi_image", values)
    values["useapi_image_model"] = next(
        model for model in admission.useapi.IMAGE_MODELS if admission.useapi.image_spends_credits(model)
    )
    _reject(params, "Confirm useapi.net Charge Required")
    state["useapi_confirm_charge"] = True
    state["useapi_confirm_charge_scope"] = video_providers.material_charge_scope(
        admission.material_billing.charge_signature("useapi", values), _params("useapi"), "none", None,
    )
    _reject(params, "Confirm useapi.net Charge Required")
    signature = admission.material_billing.charge_signature("useapi_image", values)
    state["useapi_confirm_charge_scope"] = video_providers.material_charge_scope(signature, params, "none", None)
    inputs = _admit(params)
    assert inputs["loomloom_video_request"] is None
    assert inputs["material_charge_signature"] == signature


def test_aigei_does_not_accept_consent_from_a_different_key(settings):
    values, state = settings
    params = _params("aigei")
    _reject(params, "aigei.key_required")
    values["aigei_api_key"] = "test-A"
    signature = admission.aigei.key_fingerprint(values["aigei_api_key"])
    state.update(aigei_confirm_charge=True, aigei_charge_signature=signature)
    assert _admit(params)["aigei_charge_signature"] == signature
    values["aigei_api_key"] = "test-B"
    _reject(params, "Confirm Aigei Charge Required")


@pytest.mark.parametrize(("source", "key", "missing", "confirm", "scope_key", "handoff_key"), [
    ("jalapeno", "jalapeno_video_api_key", "Jalapeno Cloud video requires an API key",
     "Confirm Jalapeno Cloud Charge Required", "jalapeno_charge_signature", "jalapeno_video_endpoint"),
    ("infistar", "infistar_video_api_key", "Please Enter the Infistar API Key",
     "Confirm Infistar Charge Required", "infistar_charge_scope", "infistar_charge_signature"),
    ("hiapi", "hiapi_video_api_key", "HiAPI video generation requires an API key",
     "Confirm HiAPI Charge Required", "hiapi_charge_scope", "hiapi_video_settings"),
    ("hotapi", "hotapi_video_api_key", "HotAPI video generation requires an API key",
     "Confirm HotAPI Charge Required", "hotapi_charge_scope", "hotapi_video_settings"),
    ("modelflare", "modelflare_video_api_key", "Modelflare video requires an API key",
     "Confirm Modelflare Charge Required", "modelflare_charge_scope", "modelflare_charge_signature"),
    ("beatapi", "beatapi_video_api_key", "BeatAPI video generation requires an API key",
     "Confirm BeatAPI Charge Required", "beatapi_charge_scope", "beatapi_charge_signature"),
    ("apimodels", "apimodels_video_api_key", "APIMODELS video generation requires an API key",
     "Confirm APIMODELS Charge Required", "apimodels_charge_scope", "apimodels_charge_signature"),
])
def test_scoped_video_consent_does_not_carry_to_a_different_task_or_account(
    settings, source, key, missing, confirm, scope_key, handoff_key,
):
    values, state = settings
    params = _params(source, video_count=1)
    _reject(params, missing)
    values[key] = "test-A"
    _reject(params, confirm)
    if source == "jalapeno":
        parsed = admission.jalapeno_video.endpoint(values)
        state[scope_key] = admission.jalapeno_charge_signature(params, values)
    elif source == "infistar":
        parsed = admission.infistar_video.charge_signature(values)
        state[scope_key] = admission.infistar_charge_scope(parsed, params)
    elif source == "hotapi":
        parsed = admission.hotapi_video.video_settings(values)
        state[scope_key] = admission.material_charge_scope(parsed.charge_signature(), params, "none", None)
    elif source == "hiapi":
        parsed = admission.hiapi_video.video_settings(values)
        state[scope_key] = admission.hiapi_charge_scope(parsed, params)
    elif source == "beatapi":
        parsed = admission.beatapi_video.video_settings(values).charge_signature()
        state[scope_key] = video_providers.material_charge_scope(parsed, params, "none", None)
    elif source == "apimodels":
        parsed = admission.apimodels_video.video_settings(values).charge_signature()
        state[scope_key] = video_providers.material_charge_scope(parsed, params, "none", None)
    else:
        modelflare_settings = admission.modelflare_video.video_settings(values)
        parsed = modelflare_settings.charge_signature()
        state[scope_key] = admission.modelflare_charge_scope(modelflare_settings, params)
    state[f"{source}_confirm_charge"] = True
    assert _admit(params)[handoff_key] == parsed
    _reject(_params(source, video_count=2), confirm)
    _reject(params.model_copy(update={"video_clip_speed": 2.0}), confirm)
    values[key] = "test-B"
    _reject(params, confirm)


@pytest.mark.parametrize(("change", "mode", "audio_id"), [
    pytest.param({"video_script": "A boat crosses the open water. " * 30}, "tts", None, id="longer-script"),
    pytest.param({"video_terms": "ocean"}, "tts", None, id="keywords-only"),
    pytest.param({"voice_name": "en-US-GuyNeural"}, "tts", None, id="voice"),
    pytest.param({"voice_rate": 1.5}, "tts", None, id="voice-rate"),
    pytest.param({}, "none", None, id="voice-mode"),
    pytest.param({}, "upload", "new-audio", id="uploaded-audio"),
])
def test_beatapi_requires_fresh_consent_after_input_change(settings, monkeypatch, change, mode, audio_id):
    values, state = settings
    values["beatapi_video_api_key"] = "synthetic-key"
    params = _params("beatapi", video_script="A boat.", video_terms="boat",
                     voice_name="en-US-JennyNeural", voice_rate=1.0)
    monkeypatch.setattr(video_providers, "st", Mock(session_state=state))

    def render(current_mode, file_id):
        audio = SimpleNamespace(file_id=file_id) if file_id else None
        video_providers.render_estimated_material_charge(params, current_mode, audio, tr=lambda key: key)

    initial_mode, initial_id = ("upload", "old-audio") if audio_id else ("tts", None)
    render(initial_mode, initial_id)
    state["beatapi_confirm_charge"] = True
    render(initial_mode, initial_id)
    assert _admit(params, initial_mode, audio=bool(initial_id), audio_id=initial_id)["beatapi_charge_signature"]

    params = params.model_copy(update=change)
    required = "Confirm BeatAPI Charge Required"
    _reject(params, required, mode, audio=bool(audio_id), audio_id=audio_id)
    render(mode, audio_id)
    assert not state["beatapi_confirm_charge"]
    _reject(params, required, mode, audio=bool(audio_id), audio_id=audio_id)
    state["beatapi_confirm_charge"] = True
    render(mode, audio_id)
    assert _admit(params, mode, audio=bool(audio_id), audio_id=audio_id)["beatapi_charge_signature"]


def test_hiapi_unsupported_aspect_is_rejected_before_enqueue(settings):
    values, _state = settings
    model, spec = next((model, spec) for model, spec in admission.hiapi_video.MODELS.items() if not spec.supports_square)
    values.update(hiapi_video_api_key="test", hiapi_video_model=model)
    _reject(_params("hiapi", video_aspect=VideoAspect.square), f"{spec.label} supports only 16:9 and 9:16")


def test_loomloom_worker_receives_only_current_confirmed_quote(settings, monkeypatch):
    _values, state = settings
    current_batch = loomloom.LoomLoomVideoBatch(({"modelChoice": "demo-model"},))
    provider_settings = loomloom.LoomLoomSettings("https://example.test", "test-token", "listing")
    backend = Mock(return_value=SimpleNamespace(settings=provider_settings))
    monkeypatch.setattr(admission, "create_loomloom_video_backend", backend)
    monkeypatch.setattr(admission, "current_loomloom_video_quote_context", lambda _: (current_batch, "current"))
    state.update(
        loomloom_video_batch=current_batch, loomloom_video_quote=SimpleNamespace(listing_version_id="version"),
        loomloom_video_input_signature="old", loomloom_video_client_request_id="request-id",
        loomloom_video_confirm_charge=True,
    )
    params = _params("loomloom")
    _reject(params, "AI Video Quote Required")
    state.update(loomloom_video_input_signature="current", loomloom_video_confirm_charge=False)
    _reject(params, "Confirm AI Video Charge Required")
    backend.assert_not_called()
    state["loomloom_video_confirm_charge"] = True
    request = _admit(params)["loomloom_video_request"]
    assert request.settings is provider_settings
    assert request.batch is current_batch
    assert request.listing_version_id == "version"
    assert request.client_request_id == "request-id"


def test_codex_image_configuration_reports_only_localized_error(settings, monkeypatch):
    capture = Mock(side_effect=codex_oauth.CodexError("account_missing", provider="Codex"))
    monkeypatch.setattr(codex_image, "capture_context", capture)
    _reject(
        _params("codex_image"), "Connect Codex in Settings",
        tr={"account_missing": "Connect {provider} in Settings"}.__getitem__,
    )
    capture.assert_called_once_with({})


def test_openai_image_admits_a_local_gateway_without_credentials(settings):
    values, _state = settings
    params = _params("openai_image")
    values["openai_image_base_url"] = "http://127.0.0.1:9/v1"
    _reject(params, "Please Configure the OpenAI Image Source")
    values["openai_image_model"] = "offline-model"
    assert _admit(params)["loomloom_video_request"] is None


@pytest.mark.parametrize(("kind", "service", "message"), [
    ("sonilo", admission.sonilo_service, "Sonilo API Key Required"),
    ("elevenlabs", admission.elevenlabs_music_service, "ElevenLabs API Key Required"),
    ("useapi", admission.useapi_music_service, "useapi.net Music Token Required"),
])
def test_silent_music_does_not_require_credentials(settings, monkeypatch, kind, service, message):
    enabled = Mock(return_value=False)
    monkeypatch.setattr(service, "is_enabled", enabled)
    _admit(_params("local", bgm_type=kind, bgm_volume=0), local=True)
    enabled.assert_not_called()
    _reject(_params("local", bgm_type=kind, bgm_volume=0.1), message, local=True)
    enabled.assert_called_once()


@pytest.mark.parametrize(("model", "limit"), [
    ("acemusic:ace-step-1.5-xl", 512), ("acemusic:acemusic-v1", 1000),
    ("mureka:V9.5", 1000), ("minimax:music-3.0", 2000), ("tempolor:i4", 2000),
])
def test_useapi_music_prompt_is_checked_against_the_selected_model(settings, model, limit):
    values, state = settings
    values.update({"useapi_api_token": "tok", "useapi_music_model": model})
    params = _params("local", bgm_type="useapi", video_music_prompt="x" * limit)
    _confirm_music(state, params, values)
    _admit(params, local=True)
    if limit < 2000:
        _reject(
            _params("local", bgm_type="useapi", video_music_prompt="x" * (limit + 1)),
            "useapi.net Music Prompt Too Long", local=True,
        )
    else:
        # The task schema already refuses anything above the shared limit.
        with pytest.raises(ValueError, match="at most 2000 characters"):
            _params("local", bgm_type="useapi", video_music_prompt="x" * (limit + 1))
    # A silent track never reaches the service, so its prompt is not checked.
    _admit(
        _params("local", bgm_type="useapi", bgm_volume=0, video_music_prompt="x" * 2000),
        local=True,
    )


def _confirm_music(state, params, values):
    state[useapi_charge.MUSIC_CHARGE_KEY] = True
    state[f"{useapi_charge.MUSIC_CHARGE_KEY}_scope"] = useapi_charge.music_charge_scope(params, values)


def _confirm_voice(state, params, values):
    state[useapi_charge.VOICE_CHARGE_KEY] = True
    state[f"{useapi_charge.VOICE_CHARGE_KEY}_scope"] = useapi_charge.voice_charge_scope(params, values)


def test_an_unavailable_useapi_music_model_blocks_generation(settings):
    values, state = settings
    values.update(useapi_api_token="tok", useapi_music_model="mureka:retired-model")
    params = _params("local", bgm_type="useapi", bgm_volume=0.2)
    state[useapi_charge.MUSIC_CHARGE_KEY] = True
    _reject(params, "useapi.net Music Model Unavailable", local=True)
    assert values["useapi_music_model"] == "mureka:retired-model"
    # A silent track never reaches the service.
    _admit(params.model_copy(update={"bgm_volume": 0}), local=True)


def test_useapi_music_requires_confirmation_for_this_account_model_and_count(settings):
    values, state = settings
    values.update(useapi_api_token="tok-A", useapi_music_model="flowmusic:lyria-3.5")
    params = _params("local", bgm_type="useapi", bgm_volume=0.2, video_count=2)
    missing = "Confirm useapi.net Music Charge Required"
    _reject(params, missing, local=True)
    state[useapi_charge.MUSIC_CHARGE_KEY] = True
    _reject(params, missing, local=True)
    _confirm_music(state, params, values)
    signature = admission.useapi_audio_billing.charge_signature(params, values)
    assert _admit(params, local=True)["useapi_audio_charge_signature"] == signature
    _reject(params.model_copy(update={"video_count": 3}), missing, local=True)
    values["useapi_music_model"] = "mureka:V9.5"
    _reject(params, missing, local=True)
    values.update(useapi_api_token="tok-B", useapi_music_model="flowmusic:lyria-3.5")
    _reject(params, missing, local=True)


def test_free_useapi_audio_needs_no_confirmation_but_stays_bound_to_the_account(settings):
    values, _state = settings
    values.update(useapi_api_token="tok", useapi_music_model="acemusic:ace-step-1.5-xl")
    params = _params(
        "local", bgm_type="useapi", bgm_volume=0.2, voice_name="useapi-kling:voice_1",
    )
    inputs = _admit(params, "tts", local=True)
    assert inputs["useapi_audio_charge_signature"] == (
        admission.useapi_audio_billing.charge_signature(params, values)
    )


@pytest.mark.parametrize("voice_name", [
    "useapi-vids:Holt", "useapi-minimax:voice_1", "useapi-mureka:12345",
])
def test_paid_useapi_narration_requires_confirmation_for_this_request(settings, voice_name):
    values, state = settings
    values["useapi_api_token"] = "tok-A"
    params = _params("local", voice_name=voice_name, video_script="A short script.")
    missing = "Confirm useapi.net Voice Charge Required"
    _reject(params, missing, "tts", local=True)
    _confirm_voice(state, params, values)
    assert _admit(params, "tts", local=True)["useapi_audio_charge_signature"]
    for change in (
        {"voice_name": f"{voice_name}2"}, {"video_count": 2}, {"video_script": "A longer script."},
    ):
        _reject(params.model_copy(update=change), missing, "tts", local=True)
    values["useapi_api_token"] = "tok-B"
    _reject(params, missing, "tts", local=True)
    # Uploaded or no narration does not use the voice.
    _admit(params, "none", local=True)


@pytest.mark.parametrize("voice_name", [
    "useapi-kling:voice_1", "useapi-vids:Holt",
    "useapi-minimax:voice_1", "useapi-mureka:12345",
])
def test_useapi_voices_require_the_token(settings, monkeypatch, voice_name):
    values, state = settings
    enabled = Mock(return_value=False)
    monkeypatch.setattr(admission.useapi_audio, "is_enabled", enabled)
    _reject(
        _params("local", voice_name=voice_name), "useapi.net Voice Token Required",
        "tts", local=True,
    )
    enabled.return_value = True
    _confirm_voice(state, _params("local", voice_name=voice_name), values)
    _admit(_params("local", voice_name=voice_name), "tts", local=True)


@pytest.mark.parametrize(("mode", "audio", "restore", "message"), [
    ("upload", False, (), "Please Upload Voiceover File First"),
    ("none", False, ("custom_audio",), "Task Restore Custom Audio Warning"),
    ("tts", False, (), "No Voice Selected"),
])
def test_missing_voiceover_never_silently_switches_mode(settings, mode, audio, restore, message):
    _reject(_params("local", voice_name=""), message, mode, local=True, audio=audio, restore=restore)


class _StopPage(BaseException):
    """Match Streamlit's flow signal rather than a caught Python Exception."""


@pytest.fixture
def page(monkeypatch, tmp_path):
    ui = Mock(session_state={"pending_generation_task_id": "attempt", "local_video_materials": []}, query_params={})
    ui.stop.side_effect = _StopPage()
    monkeypatch.setattr(submission, "st", ui)
    monkeypatch.setattr(submission, "_save_runtime_config", Mock())
    monkeypatch.setattr(submission, "_add_active_generation_task", Mock())
    monkeypatch.setattr(submission, "_remove_active_generation_task", Mock())
    monkeypatch.setattr(submission, "get_reusable_full_voice_preview", Mock(return_value=None))
    monkeypatch.setattr(submission.bgm_service, "validate_bgm_upload", Mock())
    monkeypatch.setattr(submission.webui_task, "is_generation_active", Mock(return_value=False))

    def task_dir(task=""):
        directory = tmp_path / task
        directory.mkdir(exist_ok=True)
        return str(directory)

    monkeypatch.setattr(submission.utils, "task_dir", task_dir)
    worker = Mock(return_value="attempt")
    monkeypatch.setattr(submission.webui_task, "submit_generation", worker)
    return ui, worker, tmp_path


def _upload(name, payload=b"synthetic media bytes"):
    data = BytesIO(payload)
    data.name = name
    return data


def _submit(params, *, material=(), audio=None, bgm=None, mode="none"):
    submission.submit_generation_from_webui(
        params, material, audio, bgm, mode, has_local_materials=True,
        unmet_restore_requirements=(), tr=lambda key: key,
    )


@pytest.mark.parametrize(("failure", "expected"), [
    (submission.bgm_service.BgmUploadError("invalid audio"), "Invalid Background Music"),
    (submission.bgm_service.BgmServiceError("validation unavailable"), "Background Music Validation Failed"),
])
def test_bgm_failure_stops_before_other_uploads_or_worker(page, monkeypatch, failure, expected):
    ui, worker, root = page
    monkeypatch.setattr(submission.bgm_service, "save_bgm_upload", Mock(side_effect=failure))
    with pytest.raises(_StopPage):
        _submit(_params("local", bgm_type="custom", bgm_volume=0.2), bgm=_upload("song.wav"))
    ui.error.assert_called_once_with(expected)
    worker.assert_not_called()
    assert not (root / "attempt").exists()


def test_silent_uploaded_bgm_is_not_persisted_and_saved_local_material_is_reused(page, monkeypatch):
    ui, worker, root = page
    saved = root / "saved.mp4"
    saved.write_bytes(b"previous material")
    ui.session_state["local_video_materials"] = [{"provider": "local", "url": str(saved), "duration": 2}]
    persist = Mock()
    monkeypatch.setattr(submission.bgm_service, "save_bgm_upload", persist)
    params = _params("local", bgm_type="custom", bgm_volume=0, bgm_file="old.wav")
    _submit(params, bgm=_upload("song.wav"))
    persist.assert_not_called()
    queued = worker.call_args.kwargs["params"]
    assert queued.bgm_file == ""
    assert [(item.provider, item.url, item.duration) for item in queued.video_materials] == [
        ("local", str(saved), 2),
    ]


@pytest.mark.parametrize("failure", [
    submission.material_upload_service.MaterialUploadError("unsupported material"),
    submission.material_upload_service.MaterialServiceError("storage unavailable"),
])
def test_later_material_failure_removes_task_audio_but_keeps_saved_materials(page, monkeypatch, failure):
    ui, worker, root = page
    saved = root / "saved.mp4"
    saved.write_bytes(b"previous material")
    existing = [{"provider": "local", "url": str(saved), "duration": 2}]
    ui.session_state["local_video_materials"] = existing
    monkeypatch.setattr(submission, "save_uploaded_local_materials", Mock(side_effect=failure))

    with pytest.raises(_StopPage):
        _submit(_params("local"), material=[_upload("video.mp4")], audio=_upload("voice.wav"), mode="upload")
    worker.assert_not_called()
    ui.error.assert_called_once_with(str(failure))
    assert ui.session_state["local_video_materials"] is existing
    assert saved.read_bytes() == b"previous material"
    assert list((root / "attempt").iterdir()) == []


@pytest.mark.parametrize("kind", ["upload", "preview"])
@pytest.mark.parametrize("outcome", ["rejected", "deduplicated", "accepted"])
def test_only_worker_owned_task_audio_survives_handoff(page, kind, outcome):
    ui, worker, root = page
    params = _params("local")
    if kind == "preview":
        submission.get_reusable_full_voice_preview.return_value = {"audio_bytes": b"voice output", "duration": 1.0}
    active_audio = root / "existing" / "audio.mp3"
    active_audio.parent.mkdir()
    active_audio.write_bytes(b"worker owned")
    if outcome == "rejected":
        worker.side_effect = RuntimeError("queue unavailable")
        with pytest.raises(_StopPage):
            _submit(params, audio=_upload("voice.wav", b"voice output") if kind == "upload" else None)
        ui.error.assert_called_once_with("Video Generation Failed")
        assert "current_generation_task_id" not in ui.session_state
    else:
        worker.return_value = "existing" if outcome == "deduplicated" else "attempt"
        _submit(params, audio=_upload("voice.wav", b"voice output") if kind == "upload" else None)
        assert ui.session_state["current_generation_task_id"] == worker.return_value

    queued = worker.call_args.kwargs
    staged = Path(queued["params"].custom_audio_file) if kind == "upload" else Path(queued["voice_preview"]["audio_file"])
    assert staged.parent == root / "attempt"
    if outcome == "accepted":
        assert staged.read_bytes() == b"voice output"
    else:
        assert not staged.exists() and not list(staged.parent.iterdir())
    assert active_audio.read_bytes() == b"worker owned"


def test_repeat_click_rejoins_existing_worker_without_uploads_or_quote_consumption(page):
    ui, worker, root = page
    existing_audio = root / "attempt" / "audio.mp3"
    existing_audio.parent.mkdir()
    existing_audio.write_bytes(b"worker owned")
    ui.session_state["loomloom_video_quote"] = "next draft quote"
    submission.webui_task.is_generation_active.return_value = True

    _submit(_params("loomloom"), audio=_upload("narration.wav"))
    worker.assert_not_called()
    submission.bgm_service.validate_bgm_upload.assert_not_called()
    assert list(existing_audio.parent.iterdir()) == [existing_audio]
    assert existing_audio.read_bytes() == b"worker owned"
    assert ui.session_state["loomloom_video_quote"] == "next draft quote"
    assert ui.session_state["current_generation_task_id"] == "attempt"
    assert ui.query_params["generation_task"] == "attempt"
    ui.rerun.assert_called_once()


def test_voxcpm_rejects_invalid_reference_and_prompt_before_handoff(settings, monkeypatch):
    _values, state = settings
    params = _params("local", voice_name="voxcpm:default")
    ref_key = admission.VOXCPM_REFERENCE_AUDIO_ERROR_SESSION_KEY
    state[ref_key] = "bad reference"
    reference_audio = Mock(return_value=b"reference audio")
    prompt_audio = Mock(return_value=b"prompt audio")
    validate_prompt = Mock(return_value="prompt requires a transcript")
    monkeypatch.setattr(admission, "get_voxcpm_reference_audio", reference_audio)
    monkeypatch.setattr(admission, "get_voxcpm_prompt_validation_error", validate_prompt)
    monkeypatch.setattr(admission, "get_voxcpm_effective_prompt_audio", prompt_audio)
    monkeypatch.setattr(admission, "get_voxcpm_prompt_text", lambda: "Approved text")
    translations = {
        "VoxCPM Reference Audio Invalid": "Reference invalid: {error}",
        "VoxCPM Prompt Invalid": "Prompt invalid: {error}",
    }

    def tr(key):
        return translations.get(key, key)
    _reject(params, "Reference invalid: bad reference", "tts", local=True, tr=tr)
    reference_audio.assert_not_called()
    validate_prompt.assert_not_called()
    state.pop(ref_key)
    _reject(params, "Prompt invalid: prompt requires a transcript", "tts", local=True, tr=tr)
    prompt_audio.assert_not_called()
    validate_prompt.return_value = None
    handoff = _admit(params, "tts", local=True, tr=tr)
    assert handoff["voxcpm_reference_audio"] == b"reference audio"
    assert handoff["voxcpm_prompt_audio"] == b"prompt audio"
    assert handoff["voxcpm_prompt_text"] == "Approved text"


@pytest.mark.parametrize(("name", "failure", "message"), [
    ("bad.txt", None, "Unsupported Upload File Type"),
    ("voice.wav", submission.bgm_service.BgmServiceError("validator unavailable"), "validator unavailable"),
])
def test_custom_audio_validation_failures_stop_before_enqueue(page, name, failure, message):
    ui, worker, root = page
    submission.bgm_service.validate_bgm_upload.side_effect = failure
    with pytest.raises(_StopPage):
        _submit(_params("local"), audio=_upload(name), mode="upload")
    worker.assert_not_called()
    ui.error.assert_called_once_with(message)
    if failure is None:
        submission.bgm_service.validate_bgm_upload.assert_not_called()
        assert not (root / "attempt").exists()
    else:
        assert not list((root / "attempt").iterdir())


def test_enabled_uploaded_bgm_handoff_persists_only_basename(page, monkeypatch):
    _ui, worker, _root = page
    music = _upload("picked.wav")
    persist = Mock(return_value="saved-music.wav")
    monkeypatch.setattr(submission.bgm_service, "save_bgm_upload", persist)
    _submit(_params("local", bgm_type="custom", bgm_volume=0.2), bgm=music)
    persist.assert_called_once_with("picked.wav", music)
    assert worker.call_args.kwargs["params"].bgm_file == "saved-music.wav"


def test_worker_deduplicates_identical_preview_across_attempts_and_keeps_its_audio(page, monkeypatch):
    ui, _mock_worker, root = page
    worker = submission.webui_task
    enqueue = Mock()
    monkeypatch.setattr(worker, "_active_submissions", {})
    monkeypatch.setattr(worker, "_enqueue_generation", enqueue)
    monkeypatch.setattr(worker, "submit_generation", submit_to_real_worker)
    submission.get_reusable_full_voice_preview.side_effect = lambda *_: {
        "audio_bytes": b"voice output", "duration": 1.0, "audio_digest": "same-audio-digest",
    }
    _submit(_params("local"))
    queued_preview = enqueue.call_args.args[3]
    accepted_audio = Path(queued_preview["audio_file"])
    assert accepted_audio.parent == root / "attempt"
    ui.session_state["pending_generation_task_id"] = "repeat"
    _submit(_params("local"))
    enqueue.assert_called_once()
    assert ui.session_state["current_generation_task_id"] == "attempt"
    assert ui.query_params["generation_task"] == "attempt"
    assert list((root / "repeat").iterdir()) == []
    assert accepted_audio.read_bytes() == b"voice output"


@pytest.mark.parametrize("kind", ["narration", "bgm"])
@pytest.mark.parametrize("second_payload,expected_jobs", [
    (b"first audio", 1),
    (b"other audio", 2),
])
def test_paid_submission_identity_uses_uploaded_audio_content(
    page, monkeypatch, kind, second_payload, expected_jobs,
):
    ui, _mock_worker, root = page
    worker = submission.webui_task
    enqueue = Mock()
    monkeypatch.setattr(worker, "_active_submissions", {})
    monkeypatch.setattr(worker, "_enqueue_generation", enqueue)
    monkeypatch.setattr(worker, "submit_generation", submit_to_real_worker)
    monkeypatch.setattr(admission, "st", ui)
    monkeypatch.setattr(admission.config, "app", {"wavespeed_api_keys": ["test-only"]})
    bgm_dir = root / "bgm"
    bgm_dir.mkdir()
    monkeypatch.setattr(submission.bgm_service, "uploaded_bgm_dir", lambda **_: str(bgm_dir))
    monkeypatch.setattr(submission.bgm_service, "_validate_audio", Mock())
    signature = admission.material_billing.charge_signature("wavespeed")

    for task_id, payload in (("attempt", b"first audio"), ("repeat", second_payload)):
        mode = "upload" if kind == "narration" else "none"
        params = _params("wavespeed", bgm_type="custom" if kind == "bgm" else "")
        ui.session_state.update(
            pending_generation_task_id=task_id,
            wavespeed_confirm_charge=True,
            wavespeed_confirm_charge_scope=video_providers.material_charge_scope(
                signature, params, mode, None,
            ),
        )
        audio = _upload("voice.wav", payload) if kind == "narration" else None
        bgm = _upload("music.wav", payload) if kind == "bgm" else None
        _submit(params, audio=audio, bgm=bgm, mode=mode)

    assert enqueue.call_count == expected_jobs
    assert ui.query_params["generation_task"] == ("attempt" if expected_jobs == 1 else "repeat")
    if kind == "narration":
        first_params = enqueue.call_args_list[0].args[1]
        assert Path(first_params.custom_audio_file).read_bytes() == b"first audio"
        if expected_jobs == 1:
            assert not list((root / "repeat").iterdir())


@pytest.mark.parametrize("kind", ["upload", "preview"])
def test_staging_rejects_task_directory_that_is_not_owned_by_attempt(page, monkeypatch, kind):
    ui, worker, root = page
    monkeypatch.setattr(submission, "task_directory", Mock(return_value=None))
    if kind == "preview":
        submission.get_reusable_full_voice_preview.return_value = {"audio_bytes": b"voice output", "duration": 1.0}
    write_audio = Mock()
    monkeypatch.setattr(submission, "stage_task_audio", write_audio)
    with pytest.raises(_StopPage):
        _submit(_params("local"), audio=_upload("voice.wav") if kind == "upload" else None)
    write_audio.assert_not_called()
    worker.assert_not_called()
    ui.error.assert_called_once_with("Video Generation Failed")
    assert not (root / "attempt").exists()


def test_cleanup_revalidates_task_ownership_after_worker_refuses(page, monkeypatch):
    ui, worker, root = page
    validate = submission.task_output_path
    rejected_paths = []

    def reject_handoff(**kwargs):
        rejected_paths.append(kwargs["params"].custom_audio_file)
        raise RuntimeError("synthetic rejection")

    worker.side_effect = reject_handoff
    monkeypatch.setattr(
        submission, "task_output_path",
        lambda task_id, path: None if path in rejected_paths else validate(task_id, path),
    )
    with pytest.raises(_StopPage):
        _submit(_params("local"), audio=_upload("voice.wav"))
    ui.error.assert_called_once_with("Video Generation Failed")
    assert rejected_paths
    assert list((root / "attempt").iterdir()) == [Path(rejected_paths[0])]
    assert Path(rejected_paths[0]).read_bytes() == b"synthetic media bytes"


def test_pixelrouter_narration_and_script_require_fresh_consent(settings, monkeypatch):
    values, state = settings
    values["pixelrouter_api_key"] = "pr_test_" + "a" * 48
    params = _params("pixelrouter", video_script="Short script")
    ui = Mock(session_state=state)
    monkeypatch.setattr(video_providers, "st", ui)

    def render(file_id):
        video_providers.render_estimated_material_charge(
            params, "upload", SimpleNamespace(file_id=file_id), tr=lambda key: key,
        )

    render("four-seconds")
    state["pixelrouter_confirm_charge"] = True
    render("four-seconds")
    assert _admit(params, "upload", audio=True, audio_id="four-seconds")["pixelrouter_charge_signature"]
    required = "Confirm Pixel Router Charge Required"
    _reject(params, required, "upload", audio=True, audio_id="fourteen-seconds")
    render("fourteen-seconds")
    assert not state["pixelrouter_confirm_charge"]
    state["pixelrouter_confirm_charge"] = True
    params.video_script = "Much longer script. " * 50
    _reject(params, required, "upload", audio=True, audio_id="fourteen-seconds")
    render("fourteen-seconds")
    assert not state["pixelrouter_confirm_charge"]


def test_pixelrouter_script_order_toggle_requires_fresh_consent(settings, monkeypatch):
    values, state = settings
    values["pixelrouter_api_key"] = "pr_test_" + "a" * 48
    params = _params("pixelrouter", video_script="Short script", video_terms="",
                     video_clip_duration=5, match_materials_to_script=False)
    monkeypatch.setattr(video_providers, "st", Mock(session_state=state))
    audio = SimpleNamespace(file_id="same-narration")

    def render():
        video_providers.render_estimated_material_charge(params, "upload", audio, tr=lambda key: key)

    render()
    for enabled in (True, False):
        state["pixelrouter_confirm_charge"] = True
        render()
        assert _admit(params, "upload", audio=True, audio_id=audio.file_id)["pixelrouter_charge_signature"]
        params.match_materials_to_script = enabled
        _reject(params, "Confirm Pixel Router Charge Required", "upload", audio=True, audio_id=audio.file_id)
        render()
        assert not state["pixelrouter_confirm_charge"]
        _reject(params, "Confirm Pixel Router Charge Required", "upload", audio=True, audio_id=audio.file_id)
    state["pixelrouter_confirm_charge"] = True
    assert _admit(params, "upload", audio=True, audio_id=audio.file_id)["pixelrouter_charge_signature"]


def test_martllm_narration_and_script_require_fresh_consent(settings, monkeypatch):
    values, state = settings
    values["martllm_api_key"] = "mart_" + "a" * 40
    params = _params("martllm", video_script="Short script")
    ui = Mock(session_state=state)
    monkeypatch.setattr(video_providers, "st", ui)

    def render(file_id):
        video_providers.render_estimated_material_charge(
            params, "upload", SimpleNamespace(file_id=file_id), tr=lambda key: key,
        )

    render("four-seconds")
    state["martllm_confirm_charge"] = True
    render("four-seconds")
    assert _admit(params, "upload", audio=True, audio_id="four-seconds")["martllm_charge_signature"]
    required = "Confirm MartLLM Charge Required"
    _reject(params, required, "upload", audio=True, audio_id="fourteen-seconds")
    render("fourteen-seconds")
    assert not state["martllm_confirm_charge"]
    state["martllm_confirm_charge"] = True
    params.video_script = "Much longer script. " * 50
    _reject(params, required, "upload", audio=True, audio_id="fourteen-seconds")
    render("fourteen-seconds")
    assert not state["martllm_confirm_charge"]


def test_martllm_script_order_toggle_requires_fresh_consent(settings, monkeypatch):
    values, state = settings
    values["martllm_api_key"] = "mart_" + "a" * 40
    params = _params("martllm", video_script="Short script", video_terms="",
                     video_clip_duration=5, match_materials_to_script=False)
    monkeypatch.setattr(video_providers, "st", Mock(session_state=state))
    audio = SimpleNamespace(file_id="same-narration")

    def render():
        video_providers.render_estimated_material_charge(params, "upload", audio, tr=lambda key: key)

    render()
    for enabled in (True, False):
        state["martllm_confirm_charge"] = True
        render()
        assert _admit(params, "upload", audio=True, audio_id=audio.file_id)["martllm_charge_signature"]
        params.match_materials_to_script = enabled
        _reject(params, "Confirm MartLLM Charge Required", "upload", audio=True, audio_id=audio.file_id)
        render()
        assert not state["martllm_confirm_charge"]
        _reject(params, "Confirm MartLLM Charge Required", "upload", audio=True, audio_id=audio.file_id)
    state["martllm_confirm_charge"] = True
    assert _admit(params, "upload", audio=True, audio_id=audio.file_id)["martllm_charge_signature"]
