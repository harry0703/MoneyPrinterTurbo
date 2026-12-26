import json
import subprocess
from copy import deepcopy
from unittest.mock import Mock

import imageio_ffmpeg
import pytest
import requests

import cli
from app.config import config
from app.models.schema import VideoParams
from app.services import loopling_video as provider
from app.services import material, task

KEY = "test-loopling-key"
GENERATION_ID = "vgen_01test"
CLIP_URL = "https://storage.example/clip.mp4?signature=signed"


def _answer(status, body):
    response = requests.Response()
    response.status_code = status
    response._content = body if isinstance(body, bytes) else json.dumps(body).encode()
    response._content_consumed = True
    return response


def _generation(status, **fields):
    """The shape GET and POST /v1/video/generations document."""
    return {
        "id": GENERATION_ID, "object": "video.generation", "status": status,
        "model": provider.DEFAULT_MODEL, "created_at": "2026-10-04T08:12:00Z",
        **({"deadline_at": "2026-10-04T08:42:00Z", "estimated_seconds": 138}
           if status in {"queued", "running"} else {}),
        **fields,
    }


def _succeeded(**fields):
    return _answer(200, _generation("succeeded", video={"url": CLIP_URL}, usd_payg_charged=0.14, **fields))


def _refusal(status, code="insufficient_ink", message="Your balance can't cover this."):
    return _answer(status, {"error": {
        "type": "insufficient_ink_error", "code": code, "message": message, "param": None, "request_id": "r",
    }})


@pytest.fixture
def clock(monkeypatch):
    """Let polls pass without waiting."""
    now = [0.0]
    monkeypatch.setattr(provider.time, "monotonic", lambda: now[0])
    monkeypatch.setattr(provider.time, "sleep", lambda seconds: now.__setitem__(0, now[0] + seconds))
    return now


@pytest.fixture
def settings(clock, monkeypatch):
    monkeypatch.setattr(config, "app", {**config.app, "loopling_api_key": KEY, "loopling_video_model": ""})
    return provider.video_settings()


@pytest.fixture
def send(monkeypatch):
    def install(*answers):
        request = Mock(side_effect=answers)
        # Record copies: the headers of a submission are reused between attempts.
        monkeypatch.setattr(provider, "_request", lambda *args, **kwargs: request(*args, **deepcopy(kwargs)))
        return request
    return install


def _generate(settings, tmp_path, **overrides):
    return provider.generate_video(**{
        "search_term": "a paper boat", "video_aspect": "9:16", "output_dir": tmp_path,
        "settings": settings, **overrides,
    })


def _materials(terms, **overrides):
    return material.download_videos(**{
        "task_id": "job", "search_terms": terms, "source": "loopling",
        "audio_duration": 7.0, "max_clip_duration": 5, **overrides,
    })


def _submissions(request):
    return [call for call in request.call_args_list if call.args[0] == "POST"]


def test_clip_is_submitted_polled_and_downloaded_without_leaking_the_key(monkeypatch, tmp_path, settings):
    clip = tmp_path / "fixture.mp4"
    subprocess.run(
        [
            imageio_ffmpeg.get_ffmpeg_exe(), "-v", "error", "-f", "lavfi",
            "-i", "color=c=blue:s=36x64:d=5:r=4", "-c:v", "libx264", str(clip),
        ],
        check=True, capture_output=True,
    )
    post = Mock(return_value=_answer(202, _generation("queued")))
    get = Mock(side_effect=[
        _answer(200, _generation("running", progress=40)), _succeeded(), _answer(200, clip.read_bytes()),
    ])
    monkeypatch.setattr(provider.requests, "post", post)
    monkeypatch.setattr(provider.requests, "get", get)

    result = _generate(settings, tmp_path / "output")

    assert post.call_args.args == ("https://loopling.ai/v1/video/generations",)
    assert post.call_args.kwargs["json"] == {
        "model": "seedance-2.0-mini", "prompt": "a paper boat", "resolution": "480p",
        "aspect_ratio": "9:16", "duration": 5, "generate_audio": False,
        "metadata": {"client": "MoneyPrinterTurbo"},
    }
    assert post.call_args.kwargs["headers"]["Idempotency-Key"].startswith("mpt-")
    *polls, download = get.call_args_list
    assert [poll.args for poll in polls] == [(f"https://loopling.ai/v1/video/generations/{GENERATION_ID}",)] * 2
    assert all(poll.kwargs["headers"] == {"Authorization": f"Bearer {KEY}"} for poll in polls)
    assert download.args == (CLIP_URL,) and download.kwargs["headers"] == {}
    assert all(call.kwargs["allow_redirects"] is False for call in [post.call_args, *get.call_args_list])
    assert result.duration == pytest.approx(5, abs=0.3)
    assert result.source_info["asset_id"] == GENERATION_ID
    assert "signature" not in str(result.source_info) and KEY not in str(result)


@pytest.mark.parametrize("unclear", [
    requests.ConnectionError(), _answer(502, b"<html>Bad gateway</html>"), _answer(408, b""),
    _refusal(500), _refusal(409), _answer(202, {"status": "queued"}),
])
def test_unclear_submission_is_repeated_with_the_same_key_and_body(send, settings, unclear):
    request = send(unclear, _answer(202, _generation("queued")))

    payload = provider.build_payload(settings.model, "a paper boat", provider.VideoAspect.square)
    assert provider._submit(payload, settings)["id"] == GENERATION_ID

    first, second = request.call_args_list
    assert first.kwargs["headers"]["Idempotency-Key"] == second.kwargs["headers"]["Idempotency-Key"]
    assert first.kwargs["json"] == second.kwargs["json"] == payload


@pytest.mark.parametrize("answers", [
    [requests.Timeout()] * provider.SUBMIT_ATTEMPTS,
    [requests.Timeout(), _refusal(429)],  # the first submission may still have been accepted
])
def test_unconfirmed_submission_stops_further_purchases(send, settings, answers):
    request = send(*answers)

    with pytest.raises(provider.LooplingVideoError, match="unconfirmed.*before retrying.*mpt-"):
        _materials(["paper boat", "quiet pond"])
    assert request.call_count == len(answers)
    assert len({call.kwargs["headers"]["Idempotency-Key"] for call in _submissions(request)}) == 1


@pytest.mark.parametrize("status", [400, 401, 402, 403, 422, 429, 502, 503])
def test_refusal_is_final_and_shows_the_api_message_without_the_key(send, tmp_path, settings, status):
    request = send(_refusal(status, message=f"Refused for {KEY}: needs $0.14, only $0.00 is left. " + "x" * 2000))

    with pytest.raises(provider.LooplingVideoError, match=f"refused: HTTP {status} insufficient_ink Refused") as caught:
        _generate(settings, tmp_path)
    assert request.call_count == 1
    assert KEY not in str(caught.value) and len(str(caught.value)) < 600
    assert "needs USD 0.14, only USD 0.00 is left" in str(caught.value)
    assert caught.value.task_id == ""


@pytest.mark.parametrize("status", ["failed", "cancelled"])
def test_failed_clip_stops_the_task_and_keeps_its_id(monkeypatch, send, tmp_path, settings, status):
    request = send(
        _answer(202, _generation("queued")),
        _answer(200, _generation(status, error={"code": "content_rejected", "message": "Change the prompt."})),
    )
    monkeypatch.setattr(task.sm, "state", task.sm.MemoryState())
    monkeypatch.setattr(task.utils, "task_dir", lambda *_: str(tmp_path))
    task.sm.state.update_task("job")
    params = VideoParams(video_subject="Boats", video_source="loopling")

    assert task.get_video_materials("job", params, ["paper boat", "quiet pond"], 7.0) is None

    assert len(_submissions(request)) == 1
    failed = str(task.sm.state.get_task("job"))
    assert f"'loopling_generation_id': '{GENERATION_ID}'" in failed
    assert "Change the prompt." in failed


def test_polling_outlasts_an_outage_and_follows_a_deadline_that_moves(send, tmp_path, settings, clock):
    moved = _generation("running", deadline_at="2026-10-04T09:42:00Z")
    outage = [requests.ConnectionError(), _answer(503, b""), _answer(429, {})] * 60
    send(_answer(202, _generation("queued")), *outage[:100], _answer(200, moved), *outage, _succeeded())

    assert provider._wait(provider._submit({}, settings), settings)["status"] == "succeeded"
    # Past the first deadline of 30 minutes, within the one that replaced it.
    assert 31 * 60 < clock[0] < 91 * 60


def test_waiting_ends_a_minute_after_the_deadline_and_keeps_the_id(monkeypatch, settings, clock):
    monkeypatch.setattr(provider, "_request", lambda *_, **__: _answer(200, _generation("running")))

    with pytest.raises(provider.LooplingVideoError, match="deadline") as caught:
        provider._wait(_generation("queued"), settings)
    assert caught.value.task_id == GENERATION_ID
    assert clock[0] == pytest.approx(31 * 60, abs=30)


def test_unreadable_status_keeps_the_id(send, settings):
    send(_refusal(401, "invalid_api_key", "The API key was revoked."))

    with pytest.raises(provider.LooplingVideoError, match="revoked.*may still finish") as caught:
        provider._wait(_generation("queued"), settings)
    assert caught.value.task_id == GENERATION_ID


@pytest.mark.parametrize("video", [
    None, {"url": "http://storage.example/clip.mp4"}, {"url": "https://user:pass@storage.example/clip.mp4"},
    {"url": CLIP_URL},
])
def test_paid_clip_that_cannot_be_downloaded_keeps_its_id_and_buys_no_other(send, settings, video):
    request = send(
        _answer(202, _generation("queued")), _answer(200, _generation("succeeded", video=video)),
        _answer(403, b"expired"),
    )

    with pytest.raises(provider.LooplingVideoError, match="downloaded again at no cost") as caught:
        _materials(["paper boat", "quiet pond"])
    assert caught.value.task_id == GENERATION_ID and "signature" not in str(caught.value)
    assert len(_submissions(request)) == 1
    # Only a proper HTTPS link without credentials is ever contacted.
    assert request.call_count == (3 if video == {"url": CLIP_URL} else 2)


def test_material_entry_buys_only_the_clips_it_needs(monkeypatch, send, tmp_path, settings):
    request = send(*[_answer(202, _generation("queued")), _succeeded()] * 2)
    monkeypatch.setattr(provider, "download_content", lambda *_, **__: (tmp_path / "clip.mp4", 5.0, 480, 864))

    assert len(_materials(["paper boat", "quiet pond", "unused"])) == 2
    prompts = [call.kwargs["json"]["prompt"] for call in _submissions(request)]
    assert prompts == ["paper boat", "quiet pond"]
    assert len({call.kwargs["headers"]["Idempotency-Key"] for call in _submissions(request)}) == 2


@pytest.mark.parametrize("source", ["hotapi", "loopling"])
def test_pipeline_buys_materials_for_the_measured_narration(monkeypatch, tmp_path, settings, source):
    monkeypatch.setitem(config.app, "hotapi_api_key", "test-hotapi-key")
    params = VideoParams(
        video_subject="A paper boat", video_source=source,
        video_script="A paper boat floats.", video_terms=["paper boat"],
        voice_name="no-voice", subtitle_enabled=False, match_materials_to_script=True,
    )
    monkeypatch.setattr(task.sm, "state", task.sm.MemoryState())
    monkeypatch.setattr(task.utils, "task_dir", lambda _: str(tmp_path))
    monkeypatch.setattr(task.utils, "check_ffmpeg_ready", lambda: True)
    monkeypatch.setattr(task.voice, "tts", Mock(return_value=object()))
    monkeypatch.setattr(task.voice, "get_audio_duration", lambda _: 4.9)
    get_materials = Mock(return_value=[str(tmp_path / "clip.mp4")])
    monkeypatch.setattr(task, "get_video_materials", get_materials)

    task.start(f"{source}-narration-duration", params, stop_at="materials")

    assert get_materials.call_args.args[3] == pytest.approx(4.9)


def test_local_errors_come_before_any_request(send, tmp_path, settings):
    request = send()

    with pytest.raises(provider.LooplingVideoError, match="prompt"):
        _materials(["paper boat", "x" * (provider.MAX_PROMPT_LENGTH + 1)])
    with pytest.raises(provider.LooplingVideoError, match="aspect ratio"):
        _generate(settings, tmp_path, video_aspect="4:3")
    with pytest.raises(provider.LooplingVideoError, match="Unsupported"):
        provider.video_settings({"loopling_api_key": KEY, "loopling_video_model": "unknown"})
    request.assert_not_called()


def test_saved_key_wins_over_the_environment(monkeypatch):
    monkeypatch.setenv("LOOPLING_API_KEY", "from-environment")
    assert provider.get_api_key({"loopling_api_key": " saved "}) == "saved"
    assert provider.get_api_key({"loopling_api_key": ""}) == "from-environment"
    monkeypatch.delenv("LOOPLING_API_KEY")
    with pytest.raises(provider.LooplingVideoError, match="requires an API key"):
        provider.video_settings({})


def test_models_that_always_have_sound_are_not_asked_to_be_silent():
    payload = provider.build_payload("kling-4.5", "a kite", provider.VideoAspect.landscape)
    assert "generate_audio" not in payload


def test_cli_requires_charge_confirmation():
    argv = ["--video-subject", "test", "--video-source", "loopling"]
    with pytest.raises(SystemExit):
        cli.parse_args(argv)
    assert cli.parse_args([*argv, "--confirm-loopling-charge"]).confirm_loopling_charge
