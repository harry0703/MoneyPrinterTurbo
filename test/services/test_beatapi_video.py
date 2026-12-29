from unittest.mock import MagicMock, Mock, call

import pytest
import requests

import cli
from app.models.schema import VideoParams
from app.services import beatapi_video as provider
from app.services import material, task, webui_task

SUBMIT_URL = f"{provider.BASE_URL}/videos/tasks"
STATUS_URL = f"{provider.BASE_URL}/tasks/task_1"


def _response(status_code, *, headers=None, **body):
    response = MagicMock(status_code=status_code, headers=headers or {})
    response.__enter__.return_value = response
    response.json.return_value = body
    return response


def _succeeded(url="https://cdn.beatapi.io/videos/task_1.mp4"):
    return _response(
        200,
        data={
            "id": "task_1",
            "object": "task",
            "task_kind": "video",
            "status": "succeeded",
            "output": {
                "media": [{"type": "video", "url": url, "mime_type": "video/mp4"}],
                "url": url,
                "r2_url": url,
            },
        },
    )


@pytest.fixture
def settings(monkeypatch):
    monkeypatch.delenv("BEATAPI_VIDEO_API_KEY", raising=False)
    monkeypatch.delenv("BEATAPI_API_KEY", raising=False)
    monkeypatch.setattr(provider.time, "sleep", lambda _: None)
    return provider.video_settings({"beatapi_video_api_key": "beatapi-secret-key"})


def test_generation_lifecycle_keeps_the_key_off_the_download(monkeypatch, tmp_path, settings):
    url = "https://cdn.beatapi.io/videos/task_1.mp4"
    sleeps = []
    monkeypatch.setattr(provider.time, "sleep", sleeps.append)
    request = Mock(side_effect=[
        _response(
            201,
            data={
                "id": "task_1", "object": "task", "task_kind": "video",
                "status": "queued", "poll_after_seconds": 8,
            },
        ),
        _response(
            429,
            headers={"Retry-After": "12"},
            error={"code": "rate_limit_exceeded", "message": "slow down", "retry_after_seconds": 12},
        ),
        _response(200, data={"id": "task_1", "status": "processing", "poll_after_seconds": 10}),
        _succeeded(url),
    ])
    monkeypatch.setattr(provider, "_request", request)
    path = tmp_path / "result.mp4"
    download = Mock(return_value=(path, 5.04, 720, 1280))
    monkeypatch.setattr(provider, "download_content", download)

    result = provider.generate_video(
        search_term="a paper boat", video_aspect="9:16", output_dir=tmp_path, settings=settings,
    )

    submit, *polls = request.call_args_list
    assert submit.args == ("POST", SUBMIT_URL)
    assert submit.kwargs["json"] == {
        "model": provider.DEFAULT_MODEL,
        "prompt": "a paper boat",
        "aspect_ratio": "9:16",
        "duration": 5,
        "resolution": "720p",
        "generate_audio": False,
    }
    assert submit.kwargs["headers"] == {"Authorization": "Bearer beatapi-secret-key"}
    assert [poll.args for poll in polls] == [("GET", STATUS_URL)] * 3
    assert all(
        poll.kwargs["headers"] == {"Authorization": "Bearer beatapi-secret-key"} for poll in polls
    )
    assert sleeps == [8.0, 12.0, 10.0]
    assert download.call_args == call(
        provider._download_request, provider="beatapi", task_id="task_1", url=url,
        headers={}, output_dir=tmp_path,
    )
    assert result.url == str(path)
    assert result.source_info["asset_id"] == "task_1"


def test_generation_falls_back_to_primary_output_url(monkeypatch, tmp_path, settings):
    url = "https://cdn.beatapi.io/videos/primary.mp4"
    request = Mock(side_effect=[
        _response(201, data={"id": "task_1", "status": "queued"}),
        _response(200, data={"id": "task_1", "status": "succeeded", "output": {"media": [], "url": url}}),
    ])
    monkeypatch.setattr(provider, "_request", request)
    path = tmp_path / "result.mp4"
    download = Mock(return_value=(path, 5.0, 1280, 720))
    monkeypatch.setattr(provider, "download_content", download)

    result = provider.generate_video(
        search_term="misty hills", video_aspect="16:9", output_dir=tmp_path, settings=settings,
    )
    assert result.url == str(path)
    assert download.call_args.kwargs["url"] == url


@pytest.mark.parametrize(
    "failure",
    [requests.Timeout(), requests.ConnectionError(), _response(408), _response(302), _response(503)],
)
def test_unconfirmed_submission_is_never_resent(monkeypatch, tmp_path, settings, failure):
    # Single POST only: a timeout, HTTP 408, redirect, or 5xx may already have
    # accepted and reserved credits on BeatAPI, so it must never auto-retry.
    request = Mock(side_effect=[failure])
    monkeypatch.setattr(provider, "_request", request)

    with pytest.raises(provider.BeatAPIVideoError, match="unconfirmed.*task history before retrying") as caught:
        provider.generate_video(
            search_term="a paper boat", video_aspect="9:16", output_dir=tmp_path,
            settings=settings,
        )
    assert "beatapi-secret-key" not in str(caught.value)
    assert request.call_count == 1


def test_rejected_submission_is_not_retried_and_hides_the_key(monkeypatch, tmp_path, settings):
    request = Mock(return_value=_response(
        402,
        error={
            "code": "insufficient_credits",
            "message": "insufficient balance for beatapi-secret-key",
            "retryable": False,
        },
    ))
    monkeypatch.setattr(provider, "_request", request)

    with pytest.raises(provider.BeatAPIVideoError, match="insufficient_credits") as caught:
        provider.generate_video(
            search_term="a paper boat", video_aspect="1:1", output_dir=tmp_path,
            settings=settings,
        )
    assert "beatapi-secret-key" not in str(caught.value)
    assert request.call_count == 1


@pytest.mark.parametrize("bad_id", ["", "../escape", "prefix-beatapi-secret-key"])
def test_invalid_task_id_fails_without_retrying(monkeypatch, tmp_path, settings, bad_id):
    request = Mock(return_value=_response(201, data={"id": bad_id, "status": "queued"}))
    monkeypatch.setattr(provider, "_request", request)

    with pytest.raises(provider.BeatAPIVideoError, match="without a valid task ID"):
        provider.generate_video(
            search_term="a paper boat", video_aspect="16:9", output_dir=tmp_path,
            settings=settings,
        )
    assert request.call_count == 1


def test_failed_generation_keeps_the_task_id_and_hides_the_key(monkeypatch, tmp_path, settings):
    request = Mock(side_effect=[
        _response(201, data={"id": "task_1", "status": "queued"}),
        _response(
            200,
            data={
                "id": "task_1",
                "status": "failed",
                "error_code": "content_policy_violation",
                "error_message": "blocked for beatapi-secret-key",
                "error": {
                    "code": "content_policy_violation",
                    "message": "blocked for beatapi-secret-key",
                    "retryable": False,
                },
            },
        ),
    ])
    monkeypatch.setattr(provider, "_request", request)

    with pytest.raises(provider.BeatAPIVideoError, match="content_policy_violation") as caught:
        provider.generate_video(
            search_term="a paper boat", video_aspect="16:9", output_dir=tmp_path,
            settings=settings,
        )
    assert caught.value.task_id == "task_1"
    assert "beatapi-secret-key" not in str(caught.value)


def test_polling_stops_after_consecutive_transient_failures(monkeypatch, tmp_path, settings):
    request = Mock(side_effect=[
        _response(201, data={"id": "task_1", "status": "queued"}),
        *[_response(503) for _ in range(6)],
    ])
    monkeypatch.setattr(provider, "_request", request)

    with pytest.raises(provider.BeatAPIVideoError, match="polling failed") as caught:
        provider.generate_video(
            search_term="a paper boat", video_aspect="16:9", output_dir=tmp_path,
            settings=settings,
        )
    assert caught.value.task_id == "task_1"


def test_download_failure_keeps_the_task_id(monkeypatch, tmp_path, settings):
    request = Mock(side_effect=[
        _response(201, data={"id": "task_1", "status": "queued"}),
        _succeeded(),
    ])
    monkeypatch.setattr(provider, "_request", request)
    monkeypatch.setattr(provider, "download_content", Mock(side_effect=OSError("disk full")))

    with pytest.raises(provider.BeatAPIVideoError, match="keep the task ID") as caught:
        provider.generate_video(
            search_term="a paper boat", video_aspect="16:9", output_dir=tmp_path,
            settings=settings,
        )
    assert caught.value.task_id == "task_1"


def test_each_model_only_receives_its_catalog_fields():
    muse = provider.build_payload("muse-video-2", "a kite", provider.VideoAspect.square)
    assert muse == {
        "model": "muse-video-2",
        "prompt": "a kite",
        "aspect_ratio": "1:1",
        "duration": 5,
        "resolution": "720p",
        "generate_audio": False,
    }
    happywan = provider.build_payload("happywan", "a kite", provider.VideoAspect.landscape)
    assert happywan == {
        "model": "happywan",
        "prompt": "a kite",
        "aspect_ratio": "16:9",
        "duration": 5,
        "resolution": "480p",
        "generate_audio": False,
    }
    kling = provider.build_payload("kling-v4-flash", "a kite", provider.VideoAspect.square)
    assert kling == {
        "model": "kling-v4-flash",
        "prompt": "a kite",
        "aspect_ratio": "1:1",
        "duration": 5,
        "resolution": "720p",
    }
    assert "generate_audio" not in kling
    seedance = provider.build_payload("seedance-2.6-flash", "a kite", provider.VideoAspect.portrait)
    assert seedance == {
        "model": "seedance-2.6-flash",
        "prompt": "a kite",
        "aspect_ratio": "9:16",
        "duration": 5,
        "resolution": "720p",
        "generate_audio": False,
    }


def test_settings_hides_key_in_repr_and_resolves_key_precedence(monkeypatch):
    monkeypatch.delenv("BEATAPI_VIDEO_API_KEY", raising=False)
    monkeypatch.delenv("BEATAPI_API_KEY", raising=False)

    assert provider.get_api_key({"beatapi_api_key": "llm-key"}) == "llm-key"
    monkeypatch.setenv("BEATAPI_API_KEY", "env-shared")
    assert provider.get_api_key({"beatapi_api_key": "llm-key"}) == "env-shared"
    monkeypatch.setenv("BEATAPI_VIDEO_API_KEY", "env-video")
    assert provider.get_api_key({"beatapi_api_key": "llm-key"}) == "env-video"
    assert provider.get_api_key({"beatapi_video_api_key": "explicit-key"}) == "explicit-key"

    s1 = provider.video_settings({"beatapi_video_api_key": "explicit-key", "beatapi_video_model": "muse-video-2"})
    s2 = provider.video_settings({"beatapi_video_api_key": "explicit-key", "beatapi_video_model": "happywan"})
    s3 = provider.video_settings({"beatapi_video_api_key": "other-key", "beatapi_video_model": "muse-video-2"})
    assert "explicit-key" not in repr(s1)
    assert s1.charge_signature() != s2.charge_signature()
    assert s1.charge_signature() != s3.charge_signature()


@pytest.mark.parametrize(
    "url", ["http://cdn.beatapi.io/a.mp4", "https://user:pass@cdn.beatapi.io/a.mp4"]
)
def test_download_refuses_unsafe_result_urls(url):
    with pytest.raises(ValueError, match="invalid video URL"):
        provider._download_request("GET", url)


def test_material_entry_buys_only_the_clips_it_needs(monkeypatch, tmp_path, settings):
    monkeypatch.setattr(provider, "video_settings", lambda: settings)
    submitted = []

    def request(method, url, **kwargs):
        if method == "POST":
            submitted.append(kwargs["json"]["prompt"])
            return _response(
                201,
                data={"id": f"task_{len(submitted)}", "status": "queued"},
            )
        return _succeeded()

    def download(_request, *, task_id, **kwargs):
        return tmp_path / f"{task_id}.mp4", 5.0, 720, 1280

    monkeypatch.setattr(provider, "_request", request)
    monkeypatch.setattr(provider, "download_content", download)
    monkeypatch.setattr(material, "_persist_material_sources", Mock())
    monkeypatch.setattr(material.utils, "task_dir", lambda _: str(tmp_path))

    paths = material.download_videos(
        task_id="job", search_terms=["paper boat", "quiet pond", "unused"],
        source="beatapi", audio_duration=7.0, max_clip_duration=5,
    )
    assert len(paths) == 2
    assert submitted == ["paper boat", "quiet pond"]


def test_invalid_later_prompt_fails_before_any_paid_job(monkeypatch, tmp_path, settings):
    monkeypatch.setattr(provider, "video_settings", lambda: settings)
    request = Mock()
    monkeypatch.setattr(provider, "_request", request)
    monkeypatch.setattr(material.utils, "task_dir", lambda _: str(tmp_path))

    with pytest.raises(provider.BeatAPIVideoError, match="prompt"):
        material.download_videos(
            task_id="job", search_terms=["paper boat", "x" * 5001], source="beatapi",
            audio_duration=7.0, max_clip_duration=5,
        )
    request.assert_not_called()

    # HappyWan allows up to 20000 chars per its live /v1/media/models contract.
    assert len(provider.prepare_prompt("happywan", "x" * 6000)) == 6000


def test_pipeline_buys_materials_for_the_measured_narration(monkeypatch, tmp_path, settings):
    monkeypatch.setattr(provider, "video_settings", lambda: settings)
    params = VideoParams(
        video_subject="A paper boat", video_source="beatapi",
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

    task.start("beatapi-narration-duration", params, stop_at="materials")

    assert get_materials.call_args.args[3] == pytest.approx(4.1)


def test_webui_queue_keeps_distinct_confirmed_beatapi_settings(monkeypatch, settings):
    params = VideoParams(video_subject="Boat", video_source="beatapi")
    first = settings.charge_signature()
    other = provider.video_settings({"beatapi_video_api_key": "other-key"}).charge_signature()
    enqueue = Mock()
    monkeypatch.setattr(webui_task, "_active_submissions", {})
    monkeypatch.setattr(webui_task._task_manager, "add_task", enqueue)
    monkeypatch.setattr(webui_task.sm.state, "update_task", Mock())

    for task_id, signature, expected in [
        ("first", first, "first"), ("duplicate", first, "first"), ("other", other, "other"),
    ]:
        assert webui_task.submit_generation(
            task_id, params, beatapi_charge_signature=signature,
        ) == expected

    assert [c.kwargs["beatapi_charge_signature"] for c in enqueue.call_args_list] == [first, other]
    assert all("hotapi_video_settings" not in c.kwargs for c in enqueue.call_args_list)


def test_stale_charge_signature_fails_in_webui_preflight(monkeypatch):
    params = VideoParams(video_subject="Boat", video_source="beatapi")
    monkeypatch.setattr(
        provider, "video_settings",
        lambda: provider.VideoSettings("beatapi-secret-key", "happywan", 8, 1800),
    )
    stale = provider.VideoSettings("beatapi-secret-key", "muse-video-2", 8, 1800).charge_signature()
    start = Mock()
    monkeypatch.setattr(webui_task.tm, "start", start)
    marked = Mock(return_value={"failed": True})
    monkeypatch.setattr(webui_task.tm, "_mark_task_failed", marked)

    webui_task._run_generation(
        task_id="t1", params=params, capture_logs=False, beatapi_charge_signature=stale,
    )
    start.assert_not_called()
    marked.assert_called_once()
    assert marked.call_args.args[1] == "preflight"
    assert "confirm the charge again" in marked.call_args.args[2]


def test_cli_requires_charge_confirmation():
    argv = ["--video-subject", "test", "--video-source", "beatapi"]
    with pytest.raises(SystemExit):
        cli.parse_args(argv)
    assert cli.parse_args([*argv, "--confirm-beatapi-charge"]).confirm_beatapi_charge

    params = VideoParams(video_subject="test", video_source="beatapi")
    batch_kwargs = dict(
        stop_at="video",
        custom_position_is_explicit=False,
        wavespeed_charge_confirmed=False,
        seedance_charge_confirmed=False,
        ofox_charge_confirmed=False,
        metaso_minimax_charge_confirmed=False,
        muapi_charge_confirmed=False,
    )
    with pytest.raises(ValueError, match="--confirm-beatapi-charge"):
        cli._validate_batch_task_params(params, beatapi_charge_confirmed=False, **batch_kwargs)
    cli._validate_batch_task_params(params, beatapi_charge_confirmed=True, **batch_kwargs)


def test_agent_helper_checks_beatapi_key_and_charge_confirmation(monkeypatch, tmp_path):
    import importlib.util
    from pathlib import Path

    spec = importlib.util.spec_from_file_location(
        "mpt_agent_under_test",
        Path(__file__).resolve().parents[2] / "docs" / "skill" / "mpt_agent.py",
    )
    agent = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(agent)

    cfg = tmp_path / "config.toml"
    cfg.write_text(
        '[app]\nllm_provider = "openai"\nopenai_api_key = "llm-key"\n'
        'beatapi_video_api_key = ""\n',
        encoding="utf-8",
    )
    monkeypatch.delenv("BEATAPI_VIDEO_API_KEY", raising=False)
    monkeypatch.delenv("BEATAPI_API_KEY", raising=False)

    _, missing = agent.missing_config(cfg, ["--video-source", "beatapi"])
    assert "beatapi_video_api_key" in missing
    assert "confirm_beatapi_charge" in missing

    monkeypatch.setenv("BEATAPI_API_KEY", "shared-env-key")
    _, missing = agent.missing_config(
        cfg, ["--video-source", "beatapi", "--confirm-beatapi-charge"]
    )
    assert "beatapi_video_api_key" not in missing
    assert "confirm_beatapi_charge" not in missing


def test_request_suppresses_implicit_netrc_basic_auth(monkeypatch, tmp_path):
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
    from threading import Thread

    netrc_file = tmp_path / ".netrc"
    netrc_file.write_text(
        "machine 127.0.0.1 login leaked-user password leaked-pass\n"
        "machine cdn.beatapi.io login cdn-user password cdn-pass\n",
        encoding="utf-8",
    )
    netrc_file.chmod(0o600)
    monkeypatch.setenv("NETRC", str(netrc_file))

    # Sanity check: without our auth override, requests' PreparedRequest reads .netrc.
    with requests.Session() as session:
        unprotected = session.prepare_request(
            requests.Request("GET", "https://cdn.beatapi.io/video.mp4", headers={})
        )
        assert unprotected.headers.get("Authorization", "").startswith("Basic ")
        protected = session.prepare_request(
            requests.Request(
                "GET", "https://cdn.beatapi.io/video.mp4",
                headers={}, auth=provider._no_netrc_auth,
            )
        )
        assert "Authorization" not in protected.headers

    seen_auth_headers = []

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            seen_auth_headers.append(self.headers.get("Authorization"))
            self.send_response(200)
            self.send_header("Content-Length", "2")
            self.end_headers()
            self.wfile.write(b"ok")

        def log_message(self, *_args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        monkeypatch.setattr(provider.config, "proxy", {})
        url = f"http://127.0.0.1:{server.server_port}/clip.mp4"
        with provider._request("GET", url, headers={}, timeout=5) as resp:
            assert resp.status_code == 200
        with provider._request(
            "GET", url, headers={"Authorization": "Bearer explicit-token"}, timeout=5
        ) as resp:
            assert resp.status_code == 200
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)

    assert seen_auth_headers == [None, "Bearer explicit-token"]


def test_server_wait_directives_are_honored_beyond_60s_within_run_timeout(
    monkeypatch, tmp_path, settings
):
    sleeps = []
    clock = [1000.0]

    def fake_monotonic():
        return clock[0]

    def fake_sleep(seconds):
        sleeps.append(seconds)
        clock[0] += seconds

    monkeypatch.setattr(provider.time, "monotonic", fake_monotonic)
    monkeypatch.setattr(provider.time, "sleep", fake_sleep)
    request = Mock(side_effect=[
        _response(201, data={"id": "task_1", "status": "queued", "poll_after_seconds": 75}),
        _response(
            429,
            headers={"Retry-After": "90"},
            error={"code": "rate_limit_exceeded", "message": "slow down", "retry_after_seconds": 90},
        ),
        _response(200, data={"id": "task_1", "status": "processing", "poll_after_seconds": 120}),
        _succeeded(),
    ])
    monkeypatch.setattr(provider, "_request", request)
    path = tmp_path / "result.mp4"
    monkeypatch.setattr(provider, "download_content", Mock(return_value=(path, 5.0, 720, 1280)))

    result = provider.generate_video(
        search_term="a paper boat", video_aspect="9:16", output_dir=tmp_path, settings=settings,
    )
    assert result.url == str(path)
    assert sleeps == [75.0, 90.0, 120.0]

    # When server wait exceeds remaining run_timeout, wait is bounded by deadline.
    sleeps.clear()
    clock[0] = 2000.0
    short_settings = provider.video_settings({
        "beatapi_video_api_key": "beatapi-secret-key",
        "beatapi_video_run_timeout": 45,
    })
    monkeypatch.setattr(
        provider,
        "_request",
        Mock(return_value=_response(
            201, data={"id": "task_2", "status": "queued", "poll_after_seconds": 120}
        )),
    )
    with pytest.raises(provider.BeatAPIVideoError, match="local wait timeout") as caught:
        provider.generate_video(
            search_term="a paper boat", video_aspect="9:16",
            output_dir=tmp_path, settings=short_settings,
        )
    assert caught.value.task_id == "task_2"
    assert sleeps == [45.0]


@pytest.mark.parametrize("bad_status", [{"state": "queued"}, ["processing"], 200, None])
def test_non_string_poll_status_raises_beatapi_error_with_task_id(
    monkeypatch, tmp_path, settings, bad_status
):
    monkeypatch.setattr(provider.time, "sleep", Mock())
    monkeypatch.setattr(
        provider,
        "_request",
        Mock(side_effect=[
            _response(201, data={"id": "task_bad_status", "status": "queued"}),
            _response(200, data={"id": "task_bad_status", "status": bad_status}),
        ]),
    )
    with pytest.raises(provider.BeatAPIVideoError, match="invalid task status") as caught:
        provider.generate_video(
            search_term="a paper boat", video_aspect="9:16",
            output_dir=tmp_path, settings=settings,
        )
    assert caught.value.task_id == "task_bad_status"
