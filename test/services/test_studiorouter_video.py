from copy import deepcopy
from unittest.mock import MagicMock, Mock, call

import pytest
import requests

import cli
from app import __version__
from app.models.schema import VideoParams
from app.services import material, task, webui_task
from app.services import studiorouter_video as provider

JOB = "job_1001"
VIDEOS_URL = f"{provider.BASE_URL}/videos"
FILE_URL = "https://api.studiorouter.com/files/job_1001/video.mp4"


def _response(status_code, **body):
    response = MagicMock(status_code=status_code)
    response.__enter__.return_value = response
    response.json.return_value = body
    return response


def _job(status, http_status=200, **body):
    return _response(http_status, **{"id": JOB, "status": status, "output": [], "error": None, **body})


def _succeeded(*output):
    return _job("succeeded", output=list(output))


@pytest.fixture
def settings(monkeypatch):
    monkeypatch.setattr(provider.time, "sleep", lambda _: None)
    return provider.video_settings({"studiorouter_api_key": "sr-key"})


def _use_responses(monkeypatch, *responses):
    request = Mock(side_effect=responses)
    monkeypatch.setattr(provider, "_request", request)
    return request


def _generate(tmp_path, settings, aspect="9:16"):
    return provider.generate_video(
        search_term="a paper boat", video_aspect=aspect, output_dir=tmp_path, settings=settings,
    )


def test_job_lifecycle_keeps_the_key_off_the_download(monkeypatch, tmp_path, settings):
    request = _use_responses(
        monkeypatch,
        _job("queued", 202),
        _response(429),
        requests.Timeout(),
        _job("running"),
        _succeeded(
            {"url": "https://api.studiorouter.com/files/job_1001/a.srt", "content_type": "application/x-subrip"},
            {"url": FILE_URL, "content_type": "video/mp4"},
        ),
    )
    path = tmp_path / "result.mp4"
    download = Mock(return_value=(path, 5.04, 720, 1280))
    monkeypatch.setattr(provider, "download_content", download)

    result = _generate(tmp_path, settings)

    submit, *polls = request.call_args_list
    identity = {"Authorization": "Bearer sr-key", "User-Agent": f"MoneyPrinterTurbo/{__version__}"}
    assert submit.args == ("POST", VIDEOS_URL)
    assert submit.kwargs["json"] == {
        "model": provider.DEFAULT_MODEL, "prompt": "a paper boat", "duration": 5,
        "resolution": "720p", "aspect_ratio": "9:16", "fallback": True,
    }
    assert identity.items() <= submit.kwargs["headers"].items()
    assert submit.kwargs["headers"]["Idempotency-Key"].startswith("mpt-")
    assert [poll.args for poll in polls] == [("GET", f"{VIDEOS_URL}/{JOB}")] * 4
    assert all(poll.kwargs["headers"] == identity for poll in polls)
    assert download.call_args == call(
        provider._download_request, provider="studiorouter", task_id=JOB, url=FILE_URL,
        headers={}, output_dir=tmp_path,
    )
    assert (result.url, result.duration) == (str(path), 5.04)
    assert result.source_info == {
        "provider": "studiorouter", "search_term": "a paper boat", "asset_id": JOB,
        "rendition": {"id": provider.DEFAULT_MODEL, "width": 720, "height": 1280},
    }


@pytest.mark.parametrize("failures", [
    [requests.Timeout()], [_response(408)], [_response(503)], [_response(524), requests.ConnectionError()],
])
def test_unanswered_submission_replays_the_same_request_and_key(monkeypatch, settings, failures):
    sent = []
    outcomes = iter([*failures, _job("queued")])

    def request(method, url, **kwargs):
        sent.append((method, url, deepcopy(kwargs["json"]), kwargs["headers"]["Idempotency-Key"]))
        outcome = next(outcomes)
        if isinstance(outcome, Exception):
            raise outcome
        return outcome

    monkeypatch.setattr(provider, "_request", request)
    payload = provider.build_payload(settings.model, "a paper boat", provider.VideoAspect.square)

    assert provider._submit(payload, settings) == JOB
    assert sent == [("POST", VIDEOS_URL, payload, sent[0][3])] * (len(failures) + 1)


@pytest.mark.parametrize("responses", [
    [requests.ConnectionError()] * provider.SUBMIT_ATTEMPTS,
    [_response(502)] * provider.SUBMIT_ATTEMPTS,
    [requests.Timeout(), _response(429)],
    [_response(408), _response(402)],
    [_response(302)],
    [_response(202, status="queued")],  # missing job ID
])
def test_ambiguous_submission_warns_before_another_purchase(monkeypatch, settings, responses):
    request = _use_responses(monkeypatch, *responses)

    with pytest.raises(provider.StudioRouterVideoError, match="check the Studio Router dashboard before retrying"):
        provider._submit({"model": settings.model}, settings)
    assert request.call_count == len(responses)
    assert len({item.kwargs["headers"]["Idempotency-Key"] for item in request.call_args_list}) == 1


@pytest.mark.parametrize("status", [400, 401, 422, 429])
def test_rejected_submission_is_not_retried(monkeypatch, settings, status):
    request = _use_responses(monkeypatch, _response(status))

    with pytest.raises(provider.StudioRouterVideoError, match=f"rejected: HTTP {status}"):
        provider._submit({"model": settings.model}, settings)
    request.assert_called_once()


def test_rejection_reports_the_reason_and_hides_the_key(monkeypatch, tmp_path, settings):
    _use_responses(monkeypatch, _response(402, error={
        "code": "insufficient_credits", "message": "Not enough credits for sr-key",
    }))

    with pytest.raises(provider.StudioRouterVideoError, match="insufficient_credits") as caught:
        _generate(tmp_path, settings)
    assert "sr-key" not in str(caught.value)
    assert "sr-key" not in repr(settings)


@pytest.mark.parametrize("status", ["failed", "blocked", "canceled"])
def test_unsuccessful_job_keeps_the_job_id(monkeypatch, tmp_path, settings, status):
    _use_responses(monkeypatch, _job("queued", 202), _job(status, error={
        "code": "example_code", "message": "You were not charged.",
    }))

    with pytest.raises(provider.StudioRouterVideoError, match=f"{status}: example_code") as caught:
        _generate(tmp_path, settings)
    assert caught.value.task_id == JOB


@pytest.mark.parametrize("responses, message", [
    ([_response(503)] * 6, "polling failed"),
    ([_response(404)], "status unavailable"),
    ([_job("mystery")], "unknown job status"),
    ([_succeeded()], "without a downloadable video"),
    ([_succeeded({"url": "http://example.com/a.mp4", "content_type": "video/mp4"})], "keep the job ID"),
])
def test_problems_after_acceptance_keep_the_job_id(monkeypatch, tmp_path, settings, responses, message):
    request = _use_responses(monkeypatch, _job("queued", 202), *responses)

    with pytest.raises(provider.StudioRouterVideoError, match=message) as caught:
        _generate(tmp_path, settings)
    assert caught.value.task_id == JOB
    assert [item.args[0] for item in request.call_args_list].count("POST") == 1


def test_wait_timeout_keeps_the_job_id(monkeypatch, settings):
    clock = iter([0, 0, settings.run_timeout, settings.run_timeout])
    monkeypatch.setattr(provider.time, "monotonic", lambda: next(clock))
    _use_responses(monkeypatch, _job("running"))

    with pytest.raises(provider.StudioRouterVideoError, match="local wait timeout") as caught:
        provider._wait(JOB, settings)
    assert caught.value.task_id == JOB


@pytest.mark.parametrize("url", [
    "http://api.studiorouter.com/files/a.mp4", "https://user:pass@api.studiorouter.com/files/a.mp4",
])
def test_download_refuses_unsafe_result_urls(url):
    with pytest.raises(ValueError, match="invalid video URL"):
        provider._download_request("GET", url)


@pytest.mark.parametrize("model", provider.MODELS)
def test_only_models_with_an_audio_switch_receive_it(model):
    payload = provider.build_payload(model, "a kite", provider.VideoAspect.square)
    assert payload.get("audio", True) is not provider.MODELS[model].audio_switch
    assert payload["aspect_ratio"] == "1:1"


def test_settings_validate_the_key_and_model(monkeypatch):
    monkeypatch.delenv("STUDIOROUTER_API_KEY", raising=False)
    with pytest.raises(provider.StudioRouterVideoError, match="requires an API key"):
        provider.video_settings({})
    with pytest.raises(provider.StudioRouterVideoError, match="Unsupported"):
        provider.video_settings({"studiorouter_api_key": "sr-key", "studiorouter_video_model": "other"})
    monkeypatch.setenv("STUDIOROUTER_API_KEY", "sr-env")
    assert provider.video_settings({}).key == "sr-env"
    assert provider.video_settings({"studiorouter_api_key": "sr-key"}).key == "sr-key"


def test_charge_signature_follows_the_key_and_model():
    def signature(key, model):
        return provider.video_settings({
            "studiorouter_api_key": key, "studiorouter_video_model": model,
        }).charge_signature()

    assert len({
        signature("sr-a", "wan-3.0"), signature("sr-b", "wan-3.0"), signature("sr-a", "happywan"),
    }) == 3


def test_confirmed_charge_reaches_the_queued_task(monkeypatch, settings):
    params = VideoParams(video_subject="boat", video_source="studiorouter")
    other = provider.video_settings({
        "studiorouter_api_key": "sr-key", "studiorouter_video_model": "happywan",
    })
    enqueue, start, failed = Mock(), Mock(return_value={}), Mock(return_value={})
    monkeypatch.setattr(webui_task, "_active_submissions", {})
    monkeypatch.setattr(webui_task._task_manager, "add_task", enqueue)
    monkeypatch.setattr(webui_task.sm.state, "update_task", Mock())
    monkeypatch.setattr(webui_task.tm, "start", start)
    monkeypatch.setattr(webui_task.tm, "_mark_task_failed", failed)

    for task_id, confirmed, expected in (
        ("first", settings, "first"), ("duplicate", settings, "first"), ("other", other, "other"),
    ):
        assert webui_task.submit_generation(
            task_id, params, capture_logs=False,
            studiorouter_charge_signature=confirmed.charge_signature(),
        ) == expected
    assert [item.kwargs["studiorouter_charge_signature"] for item in enqueue.call_args_list] == [
        settings.charge_signature(), other.charge_signature(),
    ]

    # Only the task confirmed for the current settings may start.
    monkeypatch.setattr(provider, "video_settings", lambda: settings)
    for item in enqueue.call_args_list:
        item.args[0](**item.kwargs)
    assert [item.kwargs["task_id"] for item in start.call_args_list] == ["first"]
    assert [item.args[:2] for item in failed.call_args_list] == [("other", "preflight")]


def test_confirmed_charge_starts_the_pipeline(monkeypatch, settings):
    # Keep the real task.start: a Mock would accept arguments its signature rejects.
    monkeypatch.setattr(provider, "video_settings", lambda: settings)
    monkeypatch.setattr(webui_task.sm, "state", webui_task.sm.MemoryState())
    pipeline = Mock(return_value={"videos": ["final-1.mp4"]})
    monkeypatch.setattr(webui_task.tm, "_run_pipeline", pipeline)

    result = webui_task._run_generation(
        task_id="confirmed", params=VideoParams(video_subject="boat", video_source="studiorouter"),
        capture_logs=False, studiorouter_charge_signature=settings.charge_signature(),
    )

    assert result == {"videos": ["final-1.mp4"]}
    pipeline.assert_called_once()


def test_material_entry_buys_only_the_clips_it_needs(monkeypatch, tmp_path, settings):
    monkeypatch.setattr(provider, "video_settings", lambda: settings)
    submitted = []

    def request(method, url, **kwargs):
        if method == "POST":
            submitted.append(kwargs["json"]["prompt"])
            return _response(202, id=f"job_{len(submitted)}", status="queued")
        return _succeeded({"url": FILE_URL, "content_type": "video/mp4"})

    def download(_request, *, task_id, **kwargs):
        return tmp_path / f"{task_id}.mp4", 5.0, 720, 1280

    monkeypatch.setattr(provider, "_request", request)
    monkeypatch.setattr(provider, "download_content", download)
    monkeypatch.setattr(material, "_persist_material_sources", Mock())
    monkeypatch.setattr(material.utils, "task_dir", lambda _: str(tmp_path))

    paths = material.download_videos(
        task_id="job", search_terms=["paper boat", "quiet pond", "unused"], source="studiorouter",
        audio_duration=7.0, max_clip_duration=5,
    )
    assert len(paths) == 2
    assert submitted == ["paper boat", "quiet pond"]


def test_invalid_later_prompt_fails_before_any_paid_job(monkeypatch, tmp_path, settings):
    monkeypatch.setattr(provider, "video_settings", lambda: settings)
    request = _use_responses(monkeypatch)
    monkeypatch.setattr(material.utils, "task_dir", lambda _: str(tmp_path))

    with pytest.raises(provider.StudioRouterVideoError, match="prompt"):
        material.download_videos(
            task_id="job", search_terms=["paper boat", "x" * (provider.MAX_PROMPT_LENGTH + 1)],
            source="studiorouter", audio_duration=7.0, max_clip_duration=5,
        )
    request.assert_not_called()


def test_pipeline_buys_materials_for_the_measured_narration(monkeypatch, tmp_path, settings):
    monkeypatch.setattr(provider, "video_settings", lambda: settings)
    params = VideoParams(
        video_subject="A paper boat", video_source="studiorouter",
        video_script="A paper boat floats.", video_terms=["paper boat"],
        voice_name="no-voice", subtitle_enabled=False, match_materials_to_script=True,
    )
    monkeypatch.setattr(task.sm, "state", task.sm.MemoryState())
    monkeypatch.setattr(task.utils, "task_dir", lambda _: str(tmp_path))
    monkeypatch.setattr(task.utils, "check_ffmpeg_ready", lambda: True)
    monkeypatch.setattr(task.voice, "tts", Mock(return_value=object()))
    monkeypatch.setattr(task.voice, "get_audio_duration", lambda _: 4.1)
    get_materials = Mock(return_value=[str(tmp_path / "clip.mp4")])
    monkeypatch.setattr(task, "get_video_materials", get_materials)

    task.start("studiorouter-narration-duration", params, stop_at="materials")

    assert get_materials.call_args.args[3] == pytest.approx(4.1)


def test_cli_requires_charge_confirmation():
    argv = ["--video-subject", "test", "--video-source", "studiorouter"]
    with pytest.raises(SystemExit):
        cli.parse_args(argv)
    assert cli.parse_args([*argv, "--confirm-studiorouter-charge"]).confirm_studiorouter_charge
