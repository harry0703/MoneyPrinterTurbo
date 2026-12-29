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
from app.services import flatkey_video as provider
from app.services import material, task

KEY = "test-flatkey-key"
TASK_ID = "task_01test"
TASK_URL = f"https://router.flatkey.ai/v1/videos/{TASK_ID}"
STORAGE_URL = "https://storage.example/clip.mp4?signature=signed"
HEADERS = {"Authorization": f"Bearer {KEY}", "X-Title": "MoneyPrinterTurbo"}


def _answer(status, body=b"", **headers):
    response = requests.Response()
    response.status_code = status
    response.headers.update(headers)
    response._content = body if isinstance(body, bytes) else json.dumps(body).encode()
    response._content_consumed = True
    return response


def _video(status="queued", **fields):
    """The shape POST /v1/videos and GET /v1/videos/{id} document."""
    return _answer(200, {
        "id": TASK_ID, "task_id": TASK_ID, "object": "video", "model": provider.DEFAULT_MODEL,
        "status": status, "progress": 0, "created_at": 1798545600, **fields,
    })


def _refusal(status, code="insufficient_user_quota", message="The balance can't cover this."):
    return _answer(status, {"code": code, "message": message, "data": None})


@pytest.fixture
def clock(monkeypatch):
    """Let polls pass without waiting."""
    now = [0.0]
    monkeypatch.setattr(provider.time, "monotonic", lambda: now[0])
    monkeypatch.setattr(provider.time, "sleep", lambda seconds: now.__setitem__(0, now[0] + seconds))
    return now


@pytest.fixture
def settings(clock, monkeypatch):
    monkeypatch.setattr(config, "app", {**config.app, "flatkey_video_api_key": KEY, "flatkey_video_model": ""})
    return provider.video_settings()


@pytest.fixture
def send(monkeypatch):
    def install(*answers):
        request = Mock(side_effect=answers)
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
        "task_id": "job", "search_terms": terms, "source": "flatkey",
        "audio_duration": 7.0, "max_clip_duration": 5, **overrides,
    })


def _submissions(request):
    return [call for call in request.call_args_list if call.args[0] == "POST"]


def test_clip_is_ordered_polled_and_downloaded_without_leaking_the_key(monkeypatch, tmp_path, settings):
    clip = tmp_path / "fixture.mp4"
    subprocess.run(
        [
            imageio_ffmpeg.get_ffmpeg_exe(), "-v", "error", "-f", "lavfi",
            "-i", "color=c=blue:s=36x64:d=5:r=4", "-c:v", "libx264", str(clip),
        ],
        check=True, capture_output=True,
    )
    post = Mock(return_value=_video())
    get = Mock(side_effect=[
        _video("in_progress", progress=40), _video("completed", metadata={"url": STORAGE_URL}),
        _answer(302, Location=STORAGE_URL), _answer(200, clip.read_bytes()),
    ])
    monkeypatch.setattr(provider.requests, "post", post)
    monkeypatch.setattr(provider.requests, "get", get)

    result = _generate(settings, tmp_path / "output")

    assert post.call_args.args == ("https://router.flatkey.ai/v1/videos",)
    assert post.call_args.kwargs["headers"] == HEADERS
    assert post.call_args.kwargs["json"] == {
        "model": "seedance-2.0-mini", "content": [{"type": "text", "text": "a paper boat"}],
        "resolution": "480p", "ratio": "9:16", "duration": 5, "generate_audio": False,
    }
    *polls, content, download = get.call_args_list
    assert [poll.args for poll in polls] == [(TASK_URL,)] * 2 and content.args == (f"{TASK_URL}/content",)
    assert all(call.kwargs["headers"] == HEADERS for call in [*polls, content])
    # The storage link is followed without the key.
    assert download.args == (STORAGE_URL,) and download.kwargs["headers"] == {}
    assert all(call.kwargs["allow_redirects"] is False for call in [post.call_args, *get.call_args_list])
    assert result.duration == pytest.approx(5, abs=0.3)
    assert result.source_info["asset_id"] == TASK_ID
    assert "signature" not in str(result.source_info) and KEY not in str(result)


@pytest.mark.parametrize("unclear", [
    requests.ConnectionError(), _answer(502, b"<html>Bad gateway</html>"),
    _answer(502, {"message": "Bad gateway"}), _answer(504, {"error": {"code": "", "message": "Timeout"}}),
    _answer(408), _answer(200, {"status": "queued"}),
])
def test_unclear_order_is_never_repeated_and_stops_further_purchases(send, settings, unclear):
    request = send(unclear)

    with pytest.raises(provider.FlatkeyVideoError, match="unconfirmed.*usage-logs/task before retrying") as caught:
        _materials(["paper boat", "quiet pond"])
    assert request.call_count == 1
    assert caught.value.task_id == ""


@pytest.mark.parametrize("status", [400, 401, 402, 403, 404, 500, 503])
def test_refusal_is_final_and_shows_the_api_message_without_the_key(send, settings, status):
    request = send(_refusal(status, message=f"Refused for {KEY}: needs $0.16, only $0.00 is left. " + "x" * 2000))

    with pytest.raises(
        provider.FlatkeyVideoError, match=f"refused: HTTP {status} insufficient_user_quota Refused",
    ) as caught:
        _materials(["paper boat", "quiet pond"])
    assert request.call_count == 1
    assert KEY not in str(caught.value) and len(str(caught.value)) < 600
    assert "needs USD 0.16, only USD 0.00 is left" in str(caught.value)
    assert caught.value.task_id == ""


def test_invalid_key_is_a_refusal_although_its_code_is_empty(send, settings):
    send(_answer(401, {"error": {"code": "", "message": "Invalid token", "type": "new_api_error"}}))

    with pytest.raises(provider.FlatkeyVideoError, match="refused: HTTP 401 Invalid token"):
        provider._submit({}, settings)


def test_only_a_busy_model_is_asked_again(send, settings, clock):
    busy = _refusal(429, "rate_limit_exceeded", "Too many requests")
    request = send(busy, _video())
    assert provider._submit({}, settings) == TASK_ID
    assert request.call_count == 2 and clock[0] == provider.BUSY_SECONDS

    request = send(*[busy] * provider.SUBMIT_ATTEMPTS)
    with pytest.raises(provider.FlatkeyVideoError, match="refused: HTTP 429.*busy"):
        provider._submit({}, settings)
    assert request.call_count == provider.SUBMIT_ATTEMPTS

    request = send(busy, requests.Timeout())
    with pytest.raises(provider.FlatkeyVideoError, match="unconfirmed"):
        provider._submit({}, settings)
    assert request.call_count == 2


def test_failed_clip_stops_the_task_and_keeps_its_id(monkeypatch, send, tmp_path, settings):
    request = send(
        _video(), _video("failed", error={"code": "content_rejected", "message": "Change the prompt."}),
    )
    monkeypatch.setattr(task.sm, "state", task.sm.MemoryState())
    monkeypatch.setattr(task.utils, "task_dir", lambda *_: str(tmp_path))
    task.sm.state.update_task("job")
    params = VideoParams(video_subject="Boats", video_source="flatkey")

    assert task.get_video_materials("job", params, ["paper boat", "quiet pond"], 7.0) is None

    assert len(_submissions(request)) == 1
    failed = str(task.sm.state.get_task("job"))
    assert f"'flatkey_video_id': '{TASK_ID}'" in failed
    assert "refunded: content_rejected Change the prompt." in failed


def test_polling_outlasts_an_outage(send, settings, clock):
    outage = [requests.ConnectionError(), _answer(503), _answer(429, {})] * 60
    send(*outage, _video("completed"))

    provider._wait(TASK_ID, settings)
    assert clock[0] == pytest.approx(45 * 60, abs=30)


def test_waiting_ends_after_an_hour_and_keeps_the_id(monkeypatch, settings, clock):
    monkeypatch.setattr(provider, "_request", lambda *_, **__: _video("in_progress"))

    with pytest.raises(provider.FlatkeyVideoError, match="no result after 60 minutes.*may still finish") as caught:
        provider._wait(TASK_ID, settings)
    assert caught.value.task_id == TASK_ID
    assert clock[0] == pytest.approx(60 * 60, abs=30)


def test_unreadable_status_keeps_the_id(send, settings):
    send(_answer(401, {"error": {"code": "", "message": "The API key was deleted."}}))

    with pytest.raises(provider.FlatkeyVideoError, match="deleted.*may still finish") as caught:
        provider._wait(TASK_ID, settings)
    assert caught.value.task_id == TASK_ID


@pytest.mark.parametrize("answers", [
    [_answer(404, {"error": {"message": "Task not found"}})],
    [_answer(302, Location="http://storage.example/clip.mp4")],
    [_answer(302, Location="https://user:pass@storage.example/clip.mp4")],
    [_answer(302, Location=STORAGE_URL), _answer(403, b"expired")],
])
def test_paid_clip_that_cannot_be_downloaded_keeps_its_id_and_buys_no_other(send, settings, answers):
    request = send(_video(), _video("completed"), *answers)

    with pytest.raises(provider.FlatkeyVideoError, match="downloaded at no cost") as caught:
        _materials(["paper boat", "quiet pond"])
    assert caught.value.task_id == TASK_ID and "signature" not in str(caught.value)
    assert len(_submissions(request)) == 1
    # Only a proper HTTPS link without credentials is ever contacted.
    assert request.call_count == 2 + len(answers)


def test_download_limit_is_waited_out(send, settings, clock):
    request = send(_answer(429), _answer(429), _answer(200, b"clip"))

    assert provider._download_request("GET", f"{TASK_URL}/content", headers=HEADERS).content == b"clip"
    assert request.call_count == 3 and clock[0] == 2 * provider.DOWNLOAD_LIMIT_SECONDS


def test_material_entry_buys_only_the_clips_it_needs(monkeypatch, send, tmp_path, settings):
    request = send(*[_video(), _video("completed")] * 2)
    monkeypatch.setattr(provider, "download_content", lambda *_, **__: (tmp_path / "clip.mp4", 5.0, 480, 864))

    assert len(_materials(["paper boat", "quiet pond", "unused"])) == 2
    prompts = [call.kwargs["json"]["content"][0]["text"] for call in _submissions(request)]
    assert prompts == ["paper boat", "quiet pond"]


def test_pipeline_buys_materials_for_the_measured_narration(monkeypatch, tmp_path, settings):
    params = VideoParams(
        video_subject="A paper boat", video_source="flatkey",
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

    task.start("flatkey-narration-duration", params, stop_at="materials")

    assert get_materials.call_args.args[3] == pytest.approx(4.9)


def test_local_errors_come_before_any_request(send, tmp_path, settings):
    request = send()

    with pytest.raises(provider.FlatkeyVideoError, match="prompt"):
        _materials(["paper boat", "x" * (provider.MAX_PROMPT_LENGTH + 1)])
    with pytest.raises(provider.FlatkeyVideoError, match="aspect ratio"):
        _generate(settings, tmp_path, video_aspect="4:3")
    with pytest.raises(provider.FlatkeyVideoError, match="Unsupported"):
        provider.video_settings({"flatkey_video_api_key": KEY, "flatkey_video_model": "unknown"})
    request.assert_not_called()


def test_key_order_is_video_source_then_environment_then_script_models(monkeypatch):
    saved = {"flatkey_video_api_key": " video ", "flatkey_api_key": " script "}
    monkeypatch.setenv("FLATKEY_API_KEY", "environment")
    assert provider.get_api_key(saved) == "video"
    saved["flatkey_video_api_key"] = ""
    assert provider.get_api_key(saved) == "environment"
    monkeypatch.delenv("FLATKEY_API_KEY")
    assert provider.get_api_key(saved) == "script"
    with pytest.raises(provider.FlatkeyVideoError, match="requires an API key"):
        provider.video_settings({})


@pytest.mark.parametrize("model", ["MiniMax-H3", "magi-2"])
def test_models_that_always_have_sound_are_not_asked_to_be_silent(model):
    payload = provider.build_payload(model, "a kite", provider.VideoAspect.landscape)
    assert payload["ratio"] == "16:9" and "generate_audio" not in payload


def test_cli_requires_charge_confirmation():
    argv = ["--video-subject", "test", "--video-source", "flatkey"]
    with pytest.raises(SystemExit):
        cli.parse_args(argv)
    assert cli.parse_args([*argv, "--confirm-flatkey-charge"]).confirm_flatkey_charge
