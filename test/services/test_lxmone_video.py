from datetime import datetime, timedelta, timezone
from email.utils import format_datetime
import json
import subprocess
from unittest.mock import MagicMock, Mock, call

import imageio_ffmpeg
import pytest
import requests

import cli
from app.config import config
from app.models.schema import VideoAspect, VideoParams
from app.services import lxmone_video as provider
from app.services import material, material_billing, task

KEY = "lxmone-secret-key"
TASK_ID = "vid_01test"
SUBMIT_URL = f"{provider.DEFAULT_BASE_URL}/videos"
STATUS_URL = f"{provider.DEFAULT_BASE_URL}/videos/{TASK_ID}"
CONTENT_URL = f"{provider.DEFAULT_BASE_URL}/videos/{TASK_ID}/content"
CDN_URL = "https://cdn.storage.example/clips/vid_01test.mp4?signature=signed-secret"


def _response(status_code, *, headers=None, **body):
    response = MagicMock(status_code=status_code, headers=headers or {})
    response.__enter__.return_value = response
    response.json.return_value = body
    return response


def _raw_response(status_code, body, *, headers=None):
    response = requests.Response()
    response.status_code = status_code
    response.headers.update(headers or {})
    response._content = body if isinstance(body, bytes) else json.dumps(body).encode()
    response._content_consumed = True
    return response


def _completed(video_url=CDN_URL, **extra):
    payload = {"id": TASK_ID, "status": "completed", **extra}
    if video_url is not None:
        payload["video_url"] = video_url
    return _response(200, **payload)


@pytest.fixture
def settings(monkeypatch):
    monkeypatch.delenv("LXMONE_API_KEY", raising=False)
    monkeypatch.setattr(provider.time, "sleep", lambda _: None)
    monkeypatch.setattr(
        config,
        "app",
        {
            **config.app,
            "lxmone_api_key": KEY,
            "lxmone_base_url": "",
            "lxmone_video_model": "",
        },
    )
    return provider.video_settings()


def test_build_payload_uses_integer_seconds_for_catalog_models():
    default_payload = provider.build_payload(
        provider.DEFAULT_MODEL, "a paper boat", VideoAspect.portrait
    )
    assert default_payload == {
        "model": "seedance-2.6-flash",
        "prompt": "a paper boat",
        "aspect_ratio": "9:16",
        "seconds": 5,
    }
    assert type(default_payload["seconds"]) is int

    expected_seconds = {
        "seedance-2.6-flash": 5,
        "seedance-2.6": 5,
        "seedance-2.6-flash-t": 5,
        "wan3.0-fixed": 5,
        "kling-4.5-preview": 5,
        "minimax-h3-15s": 15,
        "minimax-h3-30s": 30,
    }
    for model_id, seconds in expected_seconds.items():
        payload = provider.build_payload(model_id, "misty hills", VideoAspect.landscape)
        assert payload["model"] == model_id
        assert payload["seconds"] == seconds
        assert type(payload["seconds"]) is int
        assert payload["aspect_ratio"] == "16:9"


def test_full_lifecycle_real_mp4_strips_auth_on_cdn_download(monkeypatch, tmp_path, settings):
    clip = tmp_path / "fixture.mp4"
    subprocess.run(
        [
            imageio_ffmpeg.get_ffmpeg_exe(), "-v", "error", "-f", "lavfi",
            "-i", "color=c=blue:s=36x64:d=5:r=4", "-c:v", "libx264", str(clip),
        ],
        check=True,
        capture_output=True,
    )
    post = Mock(return_value=_raw_response(201, {"id": TASK_ID, "status": "queued"}))
    get = Mock(side_effect=[
        _raw_response(200, {"id": TASK_ID, "status": "in_progress"}),
        _raw_response(200, {"id": TASK_ID, "status": "completed", "video_url": CDN_URL}),
        _raw_response(200, clip.read_bytes()),
    ])
    monkeypatch.setattr(provider.requests, "post", post)
    monkeypatch.setattr(provider.requests, "get", get)

    result = provider.generate_video(
        search_term="a paper boat",
        video_aspect="9:16",
        output_dir=tmp_path / "output",
        settings=settings,
    )

    assert post.call_args.args == (SUBMIT_URL,)
    assert post.call_args.kwargs["json"] == {
        "model": "seedance-2.6-flash",
        "prompt": "a paper boat",
        "aspect_ratio": "9:16",
        "seconds": 5,
    }
    assert post.call_args.kwargs["headers"]["Authorization"] == f"Bearer {KEY}"
    assert post.call_args.kwargs["headers"]["Idempotency-Key"].startswith("mpt-")
    assert post.call_args.kwargs["allow_redirects"] is False
    assert post.call_args.kwargs["auth"] is provider._no_netrc_auth

    *polls, download = get.call_args_list
    assert [poll.args for poll in polls] == [(STATUS_URL,)] * 2
    assert all(poll.kwargs["headers"] == {"Authorization": f"Bearer {KEY}"} for poll in polls)
    assert download.args == (CDN_URL,)
    assert download.kwargs["headers"] == {}
    assert all(call_.kwargs["allow_redirects"] is False for call_ in get.call_args_list)
    assert result.duration == pytest.approx(5.0, abs=0.3)
    assert result.source_info["asset_id"] == TASK_ID
    assert "signed-secret" not in str(result.source_info)
    assert KEY not in str(result)


def test_metadata_direct_url_downloads_without_authorization(monkeypatch, tmp_path, settings):
    direct_url = "https://cdn.storage.example/direct/clip.mp4"
    request = Mock(side_effect=[
        _response(201, id=TASK_ID, status="queued"),
        _completed(video_url=None, metadata={"direct_url": direct_url}),
    ])
    monkeypatch.setattr(provider, "_request", request)
    path = tmp_path / "result.mp4"
    download = Mock(return_value=(path, 5.0, 1280, 720))
    monkeypatch.setattr(provider, "download_content", download)

    result = provider.generate_video(
        search_term="sunrise", video_aspect="16:9", output_dir=tmp_path, settings=settings,
    )
    assert result.url == str(path)
    assert download.call_args == call(
        provider._download_request,
        provider="lxmone",
        task_id=TASK_ID,
        url=direct_url,
        headers={},
        output_dir=tmp_path,
    )


def test_content_endpoint_fallback_strips_auth_on_cdn_redirect(monkeypatch, tmp_path, settings):
    clip = tmp_path / "fixture.mp4"
    subprocess.run(
        [
            imageio_ffmpeg.get_ffmpeg_exe(), "-v", "error", "-f", "lavfi",
            "-i", "color=c=green:s=64x36:d=5:r=4", "-c:v", "libx264", str(clip),
        ],
        check=True,
        capture_output=True,
    )
    post = Mock(return_value=_raw_response(201, {"id": TASK_ID, "status": "queued"}))
    get = Mock(side_effect=[
        _raw_response(200, {"id": TASK_ID, "status": "completed"}),
        _raw_response(302, b"", headers={"Location": CDN_URL}),
        _raw_response(200, clip.read_bytes()),
    ])
    monkeypatch.setattr(provider.requests, "post", post)
    monkeypatch.setattr(provider.requests, "get", get)

    result = provider.generate_video(
        search_term="forest", video_aspect="16:9", output_dir=tmp_path / "out", settings=settings,
    )
    poll_call, content_hop, cdn_hop = get.call_args_list
    assert poll_call.args == (STATUS_URL,)
    assert content_hop.args == (CONTENT_URL,)
    assert content_hop.kwargs["headers"] == {"Authorization": f"Bearer {KEY}"}
    assert cdn_hop.args == (CDN_URL,)
    assert cdn_hop.kwargs["headers"] == {}
    assert result.source_info["asset_id"] == TASK_ID


@pytest.mark.parametrize(
    "failure",
    [
        requests.Timeout(),
        requests.ConnectionError(),
        _response(408),
        _response(409, error={"code": "conflict", "message": "in flight"}),
        _response(301, headers={"Location": "https://other.example/v1/videos"}),
        _response(302, headers={"Location": "https://other.example/v1/videos"}),
        _response(307, headers={"Location": "https://other.example/v1/videos"}),
        _response(500),
        _response(502),
        _response(503),
    ],
)
def test_single_attempt_post_never_retries_or_replays_redirects(monkeypatch, tmp_path, settings, failure):
    request = Mock(side_effect=[failure])
    monkeypatch.setattr(provider, "_request", request)

    with pytest.raises(provider.LxmoneVideoError, match="unconfirmed.*task history before retrying.*mpt-") as caught:
        provider.generate_video(
            search_term="a paper boat", video_aspect="9:16", output_dir=tmp_path, settings=settings,
        )
    assert request.call_count == 1
    assert request.call_args.args == ("POST", SUBMIT_URL)
    assert request.call_args.kwargs["headers"]["Idempotency-Key"].startswith("mpt-")
    assert KEY not in str(caught.value)


@pytest.mark.parametrize("status_code", [400, 401, 402, 403, 422, 429])
def test_rejected_post_is_single_attempt_and_redacts_key_and_dollar_sign(
    monkeypatch, tmp_path, settings, status_code
):
    request = Mock(return_value=_response(
        status_code,
        error={"code": "request_rejected", "message": f"bad key {KEY}: needs $0.20, left $0.00"},
    ))
    monkeypatch.setattr(provider, "_request", request)

    with pytest.raises(provider.LxmoneVideoError, match="rejected") as caught:
        provider.generate_video(
            search_term="a paper boat", video_aspect="1:1", output_dir=tmp_path, settings=settings,
        )
    assert request.call_count == 1
    assert KEY not in str(caught.value)
    assert "needs USD 0.20, left USD 0.00" in str(caught.value)


@pytest.mark.parametrize("bad_id", ["", "../escape", f"prefix-{KEY}"])
def test_invalid_task_id_fails_without_retrying(monkeypatch, tmp_path, settings, bad_id):
    request = Mock(return_value=_response(201, id=bad_id, status="queued"))
    monkeypatch.setattr(provider, "_request", request)

    with pytest.raises(provider.LxmoneVideoError, match="without a valid task ID"):
        provider.generate_video(
            search_term="a paper boat", video_aspect="16:9", output_dir=tmp_path, settings=settings,
        )
    assert request.call_count == 1


def test_polling_backs_off_on_429_retry_after_and_409_without_resubmitting(
    monkeypatch, tmp_path, settings
):
    sleeps = []
    clock = [1000.0]

    def fake_sleep(seconds):
        sleeps.append(seconds)
        clock[0] += seconds

    monkeypatch.setattr(provider.time, "monotonic", lambda: clock[0])
    monkeypatch.setattr(provider.time, "sleep", fake_sleep)

    http_date = format_datetime(datetime.now(timezone.utc) + timedelta(seconds=15), usegmt=True)
    request = Mock(side_effect=[
        _response(201, id=TASK_ID, status="queued"),
        _response(429, headers={"Retry-After": "12"}, error={"code": "rate_limit", "message": "slow down"}),
        _response(409, error={"code": "task_busy", "message": "still processing"}),
        _response(429, headers={"Retry-After": http_date}),
        _response(200, id=TASK_ID, status="processing"),
        _completed(),
    ])
    monkeypatch.setattr(provider, "_request", request)
    path = tmp_path / "result.mp4"
    monkeypatch.setattr(provider, "download_content", Mock(return_value=(path, 5.0, 720, 1280)))

    result = provider.generate_video(
        search_term="city rain", video_aspect="9:16", output_dir=tmp_path, settings=settings,
    )
    assert result.url == str(path)
    posts = [c for c in request.call_args_list if c.args[0] == "POST"]
    polls = [c for c in request.call_args_list if c.args[0] == "GET"]
    assert len(posts) == 1
    assert len(polls) == 5
    # 1st sleep: 429 Retry-After=12 -> 12.0
    # 2nd sleep: 409 backoff attempt 2 -> 5 * 2 = 10.0
    # 3rd sleep: 429 HTTP-date (~15s) vs exponential (5 * 4 = 20.0) -> >= 15.0
    # 4th sleep: normal poll interval -> 5.0
    assert sleeps[0] == 12.0
    assert sleeps[1] == 10.0
    assert sleeps[2] >= 14.0
    assert sleeps[3] == 5.0


@pytest.mark.parametrize("terminal_status", ["unverified", "failed", "cancelled", "expired"])
def test_unverified_and_failed_halt_cleanly_without_resubmitting(
    monkeypatch, tmp_path, settings, terminal_status
):
    request = Mock(side_effect=[
        _response(201, id=TASK_ID, status="queued"),
        _response(
            200,
            id=TASK_ID,
            status=terminal_status,
            error={"code": "policy_halt", "message": f"blocked for {KEY}"},
        ),
    ])
    monkeypatch.setattr(provider, "_request", request)
    monkeypatch.setattr(task.sm, "state", task.sm.MemoryState())
    monkeypatch.setattr(task.utils, "task_dir", lambda *_: str(tmp_path))
    task.sm.state.update_task("job")
    params = VideoParams(video_subject="Boats", video_source="lxmone")

    assert task.get_video_materials("job", params, ["paper boat", "quiet pond"], 10.0) is None

    posts = [c for c in request.call_args_list if c.args[0] == "POST"]
    assert len(posts) == 1
    failed_state = str(task.sm.state.get_task("job"))
    assert f"'lxmone_task_id': '{TASK_ID}'" in failed_state
    assert terminal_status in failed_state
    assert KEY not in failed_state


def test_unverified_in_submit_response_halts_without_polling(monkeypatch, tmp_path, settings):
    request = Mock(return_value=_response(
        200, id=TASK_ID, status="unverified", reason="safety check failed"
    ))
    monkeypatch.setattr(provider, "_request", request)

    with pytest.raises(provider.LxmoneVideoError, match="unverified.*safety check failed") as caught:
        provider.generate_video(
            search_term="test", video_aspect="16:9", output_dir=tmp_path, settings=settings,
        )
    assert caught.value.task_id == TASK_ID
    assert request.call_count == 1


@pytest.mark.parametrize("bad_status", [{"state": "queued"}, ["processing"], 200, None, "mystery_state"])
def test_invalid_or_unknown_poll_status_keeps_task_id(monkeypatch, tmp_path, settings, bad_status):
    request = Mock(side_effect=[
        _response(201, id=TASK_ID, status="queued"),
        _response(200, id=TASK_ID, status=bad_status),
    ])
    monkeypatch.setattr(provider, "_request", request)

    with pytest.raises(provider.LxmoneVideoError, match="status") as caught:
        provider.generate_video(
            search_term="test", video_aspect="9:16", output_dir=tmp_path, settings=settings,
        )
    assert caught.value.task_id == TASK_ID


def test_polling_stops_after_consecutive_server_failures(monkeypatch, tmp_path, settings):
    request = Mock(side_effect=[
        _response(201, id=TASK_ID, status="queued"),
        *[_response(503) for _ in range(provider.MAX_POLL_FAILURES + 1)],
    ])
    monkeypatch.setattr(provider, "_request", request)

    with pytest.raises(provider.LxmoneVideoError, match="polling failed") as caught:
        provider.generate_video(
            search_term="test", video_aspect="16:9", output_dir=tmp_path, settings=settings,
        )
    assert caught.value.task_id == TASK_ID


def test_polling_timeout_keeps_task_id(monkeypatch, tmp_path):
    clock = [100.0]
    monkeypatch.setattr(provider.time, "monotonic", lambda: clock[0])
    monkeypatch.setattr(provider.time, "sleep", lambda s: clock.__setitem__(0, clock[0] + s))
    short = provider.video_settings({"lxmone_api_key": KEY, "lxmone_video_run_timeout": 30})
    monkeypatch.setattr(
        provider,
        "_request",
        Mock(side_effect=[
            _response(201, id=TASK_ID, status="queued"),
            *[_response(200, id=TASK_ID, status="processing") for _ in range(20)],
        ]),
    )
    with pytest.raises(provider.LxmoneVideoError, match="local wait timeout") as caught:
        provider.generate_video(
            search_term="test", video_aspect="16:9", output_dir=tmp_path, settings=short,
        )
    assert caught.value.task_id == TASK_ID


@pytest.mark.parametrize(
    "bad_url",
    [
        "http://cdn.storage.example/clip.mp4",
        "https://user:pass@cdn.storage.example/clip.mp4",
        "file:///etc/passwd",
    ],
)
def test_download_refuses_unsafe_urls_and_keeps_task_id(monkeypatch, tmp_path, settings, bad_url):
    request = Mock(side_effect=[
        _response(201, id=TASK_ID, status="queued"),
        _completed(video_url=bad_url),
    ])
    monkeypatch.setattr(provider, "_request", request)

    with pytest.raises(provider.LxmoneVideoError, match="download or validation failed") as caught:
        provider.generate_video(
            search_term="test", video_aspect="16:9", output_dir=tmp_path, settings=settings,
        )
    assert caught.value.task_id == TASK_ID
    assert request.call_count == 2


def test_request_suppresses_implicit_netrc_basic_auth(monkeypatch, tmp_path):
    netrc_file = tmp_path / ".netrc"
    netrc_file.write_text(
        "machine cdn.storage.example login cdn-user password cdn-pass\n",
        encoding="utf-8",
    )
    netrc_file.chmod(0o600)
    monkeypatch.setenv("NETRC", str(netrc_file))

    with requests.Session() as session:
        unprotected = session.prepare_request(
            requests.Request("GET", "https://cdn.storage.example/video.mp4", headers={})
        )
        assert unprotected.headers.get("Authorization", "").startswith("Basic ")
        protected = session.prepare_request(
            requests.Request(
                "GET",
                "https://cdn.storage.example/video.mp4",
                headers={},
                auth=provider._no_netrc_auth,
            )
        )
        assert "Authorization" not in protected.headers


def test_config_key_precedence_base_url_validation_and_charge_signature(monkeypatch):
    monkeypatch.setenv("LXMONE_API_KEY", "env-key")
    assert provider.get_api_key({"lxmone_api_key": " saved-key "}) == "saved-key"
    assert provider.get_api_key({"lxmone_api_key": ""}) == "env-key"
    monkeypatch.delenv("LXMONE_API_KEY")
    with pytest.raises(provider.LxmoneVideoError, match="requires an API key"):
        provider.video_settings({})

    with pytest.raises(provider.LxmoneVideoError, match="HTTPS URL"):
        provider.video_settings({"lxmone_api_key": KEY, "lxmone_base_url": "http://lxmone.xyz/v1"})
    with pytest.raises(provider.LxmoneVideoError, match="HTTPS URL"):
        provider.video_settings({"lxmone_api_key": KEY, "lxmone_base_url": "https://u:p@lxmone.xyz/v1"})
    with pytest.raises(provider.LxmoneVideoError, match="Unsupported"):
        provider.video_settings({"lxmone_api_key": KEY, "lxmone_video_model": "unknown-model"})

    s1 = provider.video_settings({"lxmone_api_key": KEY, "lxmone_base_url": "https://lxmone.xyz/v1/"})
    s2 = provider.video_settings({"lxmone_api_key": KEY, "lxmone_video_model": "seedance-2.6"})
    s3 = provider.video_settings({"lxmone_api_key": "other-key"})
    assert s1.base_url == "https://lxmone.xyz/v1"
    assert KEY not in repr(s1)
    assert s1.charge_signature() != s2.charge_signature()
    assert s1.charge_signature() != s3.charge_signature()
    assert (
        material_billing.charge_signature("lxmone", {"lxmone_api_key": KEY})
        != material_billing.charge_signature("lxmone", {"lxmone_api_key": KEY, "lxmone_video_model": "seedance-2.6"})
    )


def test_local_preflight_fails_before_any_paid_request(monkeypatch, tmp_path, settings):
    request = Mock()
    monkeypatch.setattr(provider, "_request", request)
    monkeypatch.setattr(material.utils, "task_dir", lambda _: str(tmp_path))

    with pytest.raises(provider.LxmoneVideoError, match="prompt"):
        material.download_videos(
            task_id="job",
            search_terms=["paper boat", "x" * (provider.MAX_PROMPT_LENGTH + 1)],
            source="lxmone",
            audio_duration=7.0,
            max_clip_duration=5,
        )
    with pytest.raises(provider.LxmoneVideoError, match="aspect ratio"):
        provider.generate_video(
            search_term="paper boat", video_aspect="4:3", output_dir=tmp_path, settings=settings,
        )
    request.assert_not_called()


def test_material_entry_stops_on_coverage_with_unique_idempotency_keys(monkeypatch, tmp_path, settings):
    submitted = []

    def fake_request(method, url, **kwargs):
        if method == "POST":
            submitted.append((kwargs["json"]["prompt"], kwargs["headers"]["Idempotency-Key"]))
            return _response(201, id=f"vid_{len(submitted)}", status="queued")
        return _completed()

    monkeypatch.setattr(provider, "_request", fake_request)
    monkeypatch.setattr(
        provider,
        "download_content",
        lambda _req, *, task_id, **kwargs: (tmp_path / f"{task_id}.mp4", 5.0, 720, 1280),
    )
    monkeypatch.setattr(material, "_persist_material_sources", Mock())
    monkeypatch.setattr(material.utils, "task_dir", lambda _: str(tmp_path))

    paths = material.download_videos(
        task_id="job",
        search_terms=["paper boat", "quiet pond", "unused clip"],
        source="lxmone",
        audio_duration=7.0,
        max_clip_duration=5,
    )
    assert len(paths) == 2
    assert [prompt for prompt, _ in submitted] == ["paper boat", "quiet pond"]
    assert len({key for _, key in submitted}) == 2


def test_pipeline_uses_measured_narration_duration(monkeypatch, tmp_path, settings):
    params = VideoParams(
        video_subject="A paper boat",
        video_source="lxmone",
        video_script="A paper boat floats.",
        video_terms=["paper boat"],
        voice_name="no-voice",
        subtitle_enabled=False,
        match_materials_to_script=True,
    )
    monkeypatch.setattr(task.sm, "state", task.sm.MemoryState())
    monkeypatch.setattr(task.utils, "task_dir", lambda _: str(tmp_path))
    monkeypatch.setattr(task.utils, "check_ffmpeg_ready", lambda: True)
    monkeypatch.setattr(task.voice, "tts", Mock(return_value=object()))
    monkeypatch.setattr(task.voice, "get_audio_duration", lambda _: 4.3)
    get_materials = Mock(return_value=[str(tmp_path / "clip.mp4")])
    monkeypatch.setattr(task, "get_video_materials", get_materials)

    task.start("lxmone-narration-duration", params, stop_at="materials")

    assert get_materials.call_args.args[3] == pytest.approx(4.3)


def test_cli_single_and_batch_require_charge_confirmation():
    argv = ["--video-subject", "test", "--video-source", "lxmone"]
    with pytest.raises(SystemExit):
        cli.parse_args(argv)
    assert cli.parse_args([*argv, "--confirm-lxmone-charge"]).confirm_lxmone_charge

    params = VideoParams(video_subject="test", video_source="lxmone")
    batch_kwargs = dict(
        stop_at="video",
        custom_position_is_explicit=False,
        wavespeed_charge_confirmed=False,
        seedance_charge_confirmed=False,
        ofox_charge_confirmed=False,
        metaso_minimax_charge_confirmed=False,
        muapi_charge_confirmed=False,
    )
    with pytest.raises(ValueError, match="--confirm-lxmone-charge"):
        cli._validate_batch_task_params(params, lxmone_charge_confirmed=False, **batch_kwargs)
    cli._validate_batch_task_params(params, lxmone_charge_confirmed=True, **batch_kwargs)


def _live_seedance_26_flash_fixtures(task_id: str, cdn_url: str) -> tuple[dict, dict]:
    """Redacted response shapes captured from a live 5s seedance-2.6-flash run."""
    submit_body = {
        "id": task_id,
        "model": "seedance-2.6-flash",
        "object": "video",
        "progress": 0,
        "request_id": task_id,
        "status": "queued",
        "task_id": task_id,
    }
    completed_body = {
        "id": task_id,
        "task_id": task_id,
        "request_id": task_id,
        "status": "completed",
        "model": "seedance-2.6-flash",
        "progress": 100,
        "metadata": {"url": cdn_url, "direct_url": cdn_url},
        "url": cdn_url,
        "video_url": cdn_url,
        "result_url": cdn_url,
        "download_url": cdn_url,
        "video": {"url": cdn_url},
        "outputs": [
            {
                "content_url": cdn_url,
                "download_url": cdn_url,
                "mime_type": "video/mp4",
                "type": "video",
            }
        ],
        "completed_at": "2026-12-30T05:54:49.444849Z",
    }
    return submit_body, completed_body


def test_live_seedance_26_flash_redacted_fixture_direct_download(monkeypatch, tmp_path, settings):
    live_task_id = "video_dfa_00000000000000000000000000000000"
    live_cdn_url = "https://cdn.storage.example/clips/redacted-live.mp4?sig=redacted"
    submit_body, completed_body = _live_seedance_26_flash_fixtures(live_task_id, live_cdn_url)

    clip = tmp_path / "live_fixture.mp4"
    subprocess.run(
        [
            imageio_ffmpeg.get_ffmpeg_exe(), "-v", "error", "-f", "lavfi",
            "-i", "color=c=navy:s=854x480:d=5:r=4", "-c:v", "libx264", str(clip),
        ],
        check=True,
        capture_output=True,
    )
    post = Mock(return_value=_raw_response(200, submit_body))
    get = Mock(side_effect=[
        _raw_response(200, completed_body),
        _raw_response(200, clip.read_bytes(), headers={"Content-Type": "video/mp4"}),
    ])
    monkeypatch.setattr(provider.requests, "post", post)
    monkeypatch.setattr(provider.requests, "get", get)

    result = provider.generate_video(
        search_term="golden-hour ocean wave",
        video_aspect="16:9",
        output_dir=tmp_path / "output",
        settings=settings,
    )

    assert post.call_args.args == (SUBMIT_URL,)
    assert [c.args for c in get.call_args_list] == [
        (f"{provider.DEFAULT_BASE_URL}/videos/{live_task_id}",),
        (live_cdn_url,),
    ]
    assert get.call_args_list[0].kwargs["headers"] == {"Authorization": f"Bearer {KEY}"}
    assert get.call_args_list[1].kwargs["headers"] == {}
    assert result.duration == pytest.approx(5.0, abs=0.3)
    assert result.source_info["asset_id"] == live_task_id
    assert result.source_info["rendition"] == {
        "id": "seedance-2.6-flash", "width": 854, "height": 480,
    }


def test_live_seedance_26_flash_redacted_fixture_content_302_fallback(monkeypatch, tmp_path, settings):
    live_task_id = "video_dfa_00000000000000000000000000000001"
    live_cdn_url = "https://cdn.storage.example/clips/redacted-content.mp4?sig=redacted"
    submit_body, completed_body = _live_seedance_26_flash_fixtures(live_task_id, live_cdn_url)
    # Remove direct URL fields to exercise the /v1/videos/{id}/content 302 redirect path.
    no_direct_poll = {
        k: v for k, v in completed_body.items()
        if k not in {"video_url", "metadata", "url", "result_url", "download_url", "video", "outputs"}
    }

    clip = tmp_path / "live_content_fixture.mp4"
    subprocess.run(
        [
            imageio_ffmpeg.get_ffmpeg_exe(), "-v", "error", "-f", "lavfi",
            "-i", "color=c=teal:s=854x480:d=5:r=4", "-c:v", "libx264", str(clip),
        ],
        check=True,
        capture_output=True,
    )
    content_url = f"{provider.DEFAULT_BASE_URL}/videos/{live_task_id}/content"
    post = Mock(return_value=_raw_response(200, submit_body))
    get = Mock(side_effect=[
        _raw_response(200, no_direct_poll),
        _raw_response(
            302,
            b"",
            headers={"Location": live_cdn_url, "Content-Type": "text/html; charset=utf-8"},
        ),
        _raw_response(200, clip.read_bytes(), headers={"Content-Type": "video/mp4"}),
    ])
    monkeypatch.setattr(provider.requests, "post", post)
    monkeypatch.setattr(provider.requests, "get", get)

    result = provider.generate_video(
        search_term="golden-hour ocean wave",
        video_aspect="16:9",
        output_dir=tmp_path / "output",
        settings=settings,
    )

    assert [c.args for c in get.call_args_list] == [
        (f"{provider.DEFAULT_BASE_URL}/videos/{live_task_id}",),
        (content_url,),
        (live_cdn_url,),
    ]
    assert get.call_args_list[1].kwargs["headers"] == {"Authorization": f"Bearer {KEY}"}
    assert get.call_args_list[2].kwargs["headers"] == {}
    assert all(c.kwargs["allow_redirects"] is False for c in get.call_args_list)
    assert result.duration == pytest.approx(5.0, abs=0.3)
    assert result.source_info["asset_id"] == live_task_id
    assert result.source_info["rendition"] == {
        "id": "seedance-2.6-flash", "width": 854, "height": 480,
    }
