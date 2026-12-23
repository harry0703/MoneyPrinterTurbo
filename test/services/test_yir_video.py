from copy import deepcopy
from unittest.mock import MagicMock, Mock, call

import pytest
import requests

import cli
from app import __version__
from app.models.schema import VideoParams
from app.services import material, task
from app.services import yir_video as provider

JOBS_URL = f"{provider.BASE_URL}/jobs"
SUBMIT_URL = f"{provider.BASE_URL}/videos/generations"


def _response(code, **body):
    response = MagicMock(status_code=code)
    response.__enter__.return_value = response
    response.json.return_value = body
    return response


def _succeeded(*files):
    return _response(200, id="1001", status="succeeded", result={"files": list(files)})


def _job_not_found():
    return _response(404, error={
        "code": "YIR_JOB_NOT_FOUND", "message": "The job was not found.",
        "retryable": False, "action": "fix_request",
    })


@pytest.fixture
def settings(monkeypatch):
    monkeypatch.setattr(provider.time, "sleep", lambda _: None)
    return provider.video_settings({"yir_api_key": "yir-key"})


def test_job_lifecycle_keeps_the_key_off_the_signed_download(monkeypatch, tmp_path, settings):
    url = "https://files.yir.ai/1001.mp4?signature=x"
    request = Mock(side_effect=[
        _response(202, id="1001", status="queued"),
        _response(429),
        _response(200, id="1001", status="running"),
        _response(200, id="1001", status="delivering"),
        _succeeded(
            {"url": "https://files.yir.ai/1001.png", "media_type": "image/png"},
            {"url": url, "media_type": "video/mp4"},
        ),
    ])
    monkeypatch.setattr(provider, "_request", request)
    path = tmp_path / "result.mp4"
    download = Mock(return_value=(path, 5.04, 480, 864))
    monkeypatch.setattr(provider, "download_content", download)

    result = provider.generate_video(
        search_term="a paper boat", video_aspect="9:16", output_dir=tmp_path, settings=settings,
    )

    submit, *polls = request.call_args_list
    assert submit.args == ("POST", SUBMIT_URL)
    assert submit.kwargs["json"] == {
        "model": provider.DEFAULT_MODEL,
        "input": {"type": "text", "prompt": "a paper boat"},
        "parameters": {
            "duration": 5, "resolution": "480p", "aspect_ratio": "9:16", "generate_audio": False,
        },
    }
    assert submit.kwargs["headers"]["Authorization"] == "Bearer yir-key"
    assert submit.kwargs["headers"]["Idempotency-Key"].startswith("mpt-")
    assert submit.kwargs["headers"]["User-Agent"] == f"MoneyPrinterTurbo/{__version__}"
    assert [poll.args for poll in polls] == [("GET", f"{JOBS_URL}/1001")] * 4
    assert all(poll.kwargs["headers"] == {"Authorization": "Bearer yir-key", "User-Agent": f"MoneyPrinterTurbo/{__version__}"} for poll in polls)
    assert download.call_args == call(
        provider._download_request, provider="yir", task_id="1001", url=url,
        headers={}, output_dir=tmp_path,
    )
    assert result.url == str(path)
    assert result.source_info is not None
    assert result.source_info["asset_id"] == "1001"


def test_submit_readback_miss_replays_the_same_payload_and_key(monkeypatch, settings):
    sent = []

    def request(method, url, **kwargs):
        sent.append((method, url, deepcopy(kwargs["json"]), kwargs["headers"]["Idempotency-Key"]))
        if len(sent) == 1:
            return _job_not_found()
        return _response(202, id="1001", status="queued", error=None)

    monkeypatch.setattr(provider, "_request", request)
    payload = provider.build_payload(settings.model, "a paper boat", provider.VideoAspect.square)
    job_id, headers = provider._submit(payload, settings)

    assert job_id == "1001"
    assert sent == [("POST", SUBMIT_URL, payload, headers["Idempotency-Key"])] * 2


@pytest.mark.parametrize("responses", [
    [_job_not_found() for _ in range(provider.SUBMIT_ATTEMPTS)],
    [requests.Timeout(), _response(429)],
    [_job_not_found(), _response(402)],
    [_job_not_found(), _response(202, status="queued", error=None)],  # missing job ID
])
def test_ambiguous_submit_warns_before_another_purchase(monkeypatch, settings, responses):
    request = Mock(side_effect=responses)
    monkeypatch.setattr(provider, "_request", request)

    with pytest.raises(provider.YirVideoError, match="check the Yir console before retrying"):
        provider._submit({"model": settings.model}, settings)
    assert request.call_count == len(responses)
    assert len({item.kwargs["headers"]["Idempotency-Key"] for item in request.call_args_list}) == 1


@pytest.mark.parametrize("status", [404, 429])
def test_other_initial_client_errors_are_not_retried(monkeypatch, settings, status):
    request = Mock(return_value=_response(status))
    monkeypatch.setattr(provider, "_request", request)

    with pytest.raises(provider.YirVideoError, match=f"rejected: HTTP {status}"):
        provider._submit({"model": settings.model}, settings)
    request.assert_called_once()


def test_unanswered_submission_is_retried_with_the_same_idempotency_key(monkeypatch, tmp_path, settings):
    request = Mock(side_effect=[
        requests.Timeout(),
        _response(503, error={"code": "YIR_TEMPORARILY_UNAVAILABLE"}),
        _response(202, id="1001", status="queued"),
    ])
    monkeypatch.setattr(provider, "_request", request)

    assert provider._submit({"model": provider.DEFAULT_MODEL}, settings)[0] == "1001"
    keys = {item.kwargs["headers"]["Idempotency-Key"] for item in request.call_args_list}
    assert request.call_count == 3 and len(keys) == 1


def test_any_5xx_submission_is_retried_with_the_same_key(monkeypatch, settings):
    request = Mock(side_effect=[_response(524), _response(202, id="1001", status="queued")])
    monkeypatch.setattr(provider, "_request", request)

    assert provider._submit({"model": provider.DEFAULT_MODEL}, settings)[0] == "1001"
    assert request.call_count == 2


def test_submission_that_stays_unconfirmed_stops_without_a_new_key(monkeypatch, tmp_path, settings):
    request = Mock(side_effect=requests.ConnectionError())
    monkeypatch.setattr(provider, "_request", request)

    with pytest.raises(provider.YirVideoError, match="check the Yir console before retrying"):
        provider.generate_video(
            search_term="a paper boat", video_aspect="9:16", output_dir=tmp_path, settings=settings,
        )
    keys = {item.kwargs["headers"]["Idempotency-Key"] for item in request.call_args_list}
    assert request.call_count == provider.SUBMIT_ATTEMPTS and len(keys) == 1


def test_rejected_submission_is_not_retried_and_hides_the_key(monkeypatch, tmp_path, settings):
    request = Mock(return_value=_response(
        402, error={"code": "YIR_INSUFFICIENT_BALANCE", "message": "balance low for yir-key"},
    ))
    monkeypatch.setattr(provider, "_request", request)

    with pytest.raises(provider.YirVideoError, match="YIR_INSUFFICIENT_BALANCE") as caught:
        provider.generate_video(
            search_term="a paper boat", video_aspect="1:1", output_dir=tmp_path, settings=settings,
        )
    assert "yir-key" not in str(caught.value)
    assert request.call_count == 1


def test_failed_job_keeps_the_job_id(monkeypatch, tmp_path, settings):
    request = Mock(side_effect=[
        _response(202, id="1001", status="queued"),
        _response(200, id="1001", status="failed", error={
            "code": "YIR_CONTENT_REJECTED", "message": "The prompt was rejected.",
        }),
    ])
    monkeypatch.setattr(provider, "_request", request)

    with pytest.raises(provider.YirVideoError, match="YIR_CONTENT_REJECTED") as caught:
        provider.generate_video(
            search_term="a paper boat", video_aspect="16:9", output_dir=tmp_path, settings=settings,
        )
    assert caught.value.task_id == "1001"


def test_audio_only_models_do_not_receive_generate_audio():
    payload = provider.build_payload("minimax/minimax-h3", "a kite", provider.VideoAspect.square)
    assert payload["parameters"] == {"duration": 6, "resolution": "768P", "aspect_ratio": "1:1"}


@pytest.mark.parametrize("url", ["http://files.yir.ai/a.mp4", "https://user:pass@files.yir.ai/a.mp4"])
def test_download_refuses_unsafe_result_urls(url):
    with pytest.raises(ValueError, match="invalid video URL"):
        provider._download_request("GET", url)


def test_material_entry_buys_only_the_clips_it_needs(monkeypatch, tmp_path, settings):
    monkeypatch.setattr(provider, "video_settings", lambda: settings)
    submitted = []

    def request(method, url, **kwargs):
        if method == "POST":
            submitted.append(kwargs["json"]["input"]["prompt"])
            return _response(202, id=f"100{len(submitted)}", status="queued")
        return _succeeded({"url": "https://files.yir.ai/a.mp4", "media_type": "video/mp4"})

    def download(_request, *, task_id, **kwargs):
        return tmp_path / f"{task_id}.mp4", 5.0, 480, 864

    monkeypatch.setattr(provider, "_request", request)
    monkeypatch.setattr(provider, "download_content", download)
    monkeypatch.setattr(material, "_persist_material_sources", Mock())
    monkeypatch.setattr(material.utils, "task_dir", lambda _: str(tmp_path))

    paths = material.download_videos(
        task_id="job", search_terms=["paper boat", "quiet pond", "unused"], source="yir",
        audio_duration=7.0, max_clip_duration=5,
    )
    assert len(paths) == 2
    assert submitted == ["paper boat", "quiet pond"]


def test_invalid_later_prompt_fails_before_any_paid_job(monkeypatch, tmp_path, settings):
    monkeypatch.setattr(provider, "video_settings", lambda: settings)
    request = Mock()
    monkeypatch.setattr(provider, "_request", request)
    monkeypatch.setattr(material.utils, "task_dir", lambda _: str(tmp_path))

    with pytest.raises(provider.YirVideoError, match="prompt"):
        material.download_videos(
            task_id="job", search_terms=["paper boat", "x" * 2001], source="yir",
            audio_duration=7.0, max_clip_duration=5,
        )
    request.assert_not_called()


def test_pipeline_buys_materials_for_the_measured_narration(monkeypatch, tmp_path, settings):
    monkeypatch.setattr(provider, "video_settings", lambda: settings)
    params = VideoParams(
        video_subject="A paper boat", video_source="yir",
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

    task.start("yir-narration-duration", params, stop_at="materials")

    assert get_materials.call_args.args[3] == pytest.approx(4.1)


def test_cli_requires_charge_confirmation():
    argv = ["--video-subject", "test", "--video-source", "yir"]
    with pytest.raises(SystemExit):
        cli.parse_args(argv)
    assert cli.parse_args([*argv, "--confirm-yir-charge"]).confirm_yir_charge
