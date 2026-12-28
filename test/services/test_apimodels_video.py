"""Tests for APIMODELS (apimodels.app) asynchronous Kling / Wan / Grok video provider."""

from types import SimpleNamespace
from unittest.mock import Mock, call, patch

import pytest
import requests

import cli
from app.config import config
from app.models.schema import VideoAspect, VideoParams
from app.services import apimodels_video as provider
from app.services import material, task, webui_task


@pytest.fixture(autouse=True)
def isolated_config(monkeypatch):
    monkeypatch.setattr(config, "app", {"apimodels_video_api_key": "sk-test-apimodels"})
    monkeypatch.setattr(config, "proxy", {})
    monkeypatch.setenv("APIMODELS_VIDEO_API_KEY", "")
    monkeypatch.setenv("APIMODELS_API_KEY", "")
    monkeypatch.setattr(provider.time, "sleep", lambda _: None)


def response(body=None, status=200, headers=None, content=b"video"):
    return SimpleNamespace(
        status_code=status,
        json=lambda: body,
        headers=headers or {},
        close=Mock(),
        iter_content=lambda _: iter([content]),
    )


def test_video_key_resolution(monkeypatch):
    assert provider.get_api_key() == "sk-test-apimodels"
    config.app.clear()
    config.app.update({"openai_api_key": "other-key", "apimodels_api_key": "llm-only-key"})
    assert not provider.is_enabled()
    monkeypatch.setenv("APIMODELS_VIDEO_API_KEY", "env-video-key")
    assert provider.get_api_key() == "env-video-key"


def test_settings_validate_key_model_and_base_url(monkeypatch):
    config.app.clear()
    with pytest.raises(provider.ApimodelsVideoError, match="requires an API key"):
        provider.video_settings({})
    with pytest.raises(provider.ApimodelsVideoError, match="Unsupported APIMODELS"):
        provider.video_settings(
            {"apimodels_video_api_key": "sk-test", "apimodels_video_model": "invalid-model"}
        )
    with pytest.raises(provider.ApimodelsVideoError, match="Base URL must be an HTTP"):
        provider.video_settings(
            {
                "apimodels_video_api_key": "sk-test",
                "apimodels_video_base_url": "https://user:pass@api.apimodels.app/v1",
            }
        )
    settings = provider.video_settings({"apimodels_video_api_key": "sk-test"})
    assert "sk-test" not in repr(settings)


def test_charge_signature_binds_key_base_url_and_model():
    def sig(key, base="", model="kling-4.0-flash"):
        return provider.video_settings(
            {
                "apimodels_video_api_key": key,
                "apimodels_video_base_url": base,
                "apimodels_video_model": model,
            }
        ).charge_signature()

    assert len(
        {
            sig("sk-a"),
            sig("sk-b"),
            sig("sk-a", base="https://custom.apimodels.app/v1"),
            sig("sk-a", model="kling-4.0"),
        }
    ) == 4


@pytest.mark.parametrize(
    "model,seconds,resolution",
    [
        ("kling-4.0-flash", 5, "720p"),
        ("kling-4.0", 5, "720p"),
        ("grok-imagine-video-1.5-lite", 5, "480p"),
        ("happywan", 5, "720P"),
    ],
)
def test_model_payload_and_success(model, seconds, resolution, tmp_path):
    config.app["apimodels_video_model"] = model
    file_url = "https://api.apimodels.app/files/task-kling-1.mp4"
    with (
        patch.object(
            provider,
            "_request",
            return_value=response({"code": 200, "data": {"taskId": "task-kling-1"}}),
        ) as send,
        patch.object(provider, "_wait", return_value=file_url),
        patch.object(
            provider,
            "download_content",
            return_value=(tmp_path / "video.mp4", 5.0, 720, 1280),
        ) as download,
    ):
        item = provider.generate_video(
            search_term="  neon street in rain  ",
            video_aspect=VideoAspect.portrait,
            output_dir=tmp_path,
        )

    body = send.call_args.kwargs["json"]
    assert body["model"] == model
    assert body["duration"] == seconds
    assert body["resolution"] == resolution
    assert body["aspect_ratio"] == "9:16"
    assert body["prompt"] == "neon street in rain"
    assert download.call_args == call(
        provider._download_request,
        provider="apimodels",
        task_id="task-kling-1",
        url=file_url,
        headers={},
        output_dir=tmp_path,
    )
    assert item.provider == "apimodels"
    assert item.source_info["asset_id"] == "task-kling-1"
    assert "sk-test-apimodels" not in repr(item)


@pytest.mark.parametrize("status", [301, 302, 307, 308, 500, 502, 503])
def test_ambiguous_submission_is_never_retried(status, tmp_path):
    with patch.object(provider, "_request", return_value=response({}, status=status)) as send:
        with pytest.raises(provider.ApimodelsVideoUnconfirmedError):
            provider.generate_video(
                search_term="ocean waves",
                video_aspect=VideoAspect.landscape,
                output_dir=tmp_path,
            )
    assert send.call_count == 1


def test_network_drop_on_submission_is_never_retried(tmp_path):
    with patch.object(provider, "_request", side_effect=requests.Timeout()) as send:
        with pytest.raises(provider.ApimodelsVideoUnconfirmedError):
            provider.generate_video(
                search_term="ocean waves",
                video_aspect=VideoAspect.landscape,
                output_dir=tmp_path,
            )
    assert send.call_count == 1


def test_rejection_redacts_secret(tmp_path):
    err = response(
        {"error": {"message": "Invalid credentials for sk-test-apimodels"}}, status=401
    )
    with patch.object(provider, "_request", return_value=err):
        with pytest.raises(provider.ApimodelsVideoError) as caught:
            provider.generate_video(
                search_term="ocean waves",
                video_aspect=VideoAspect.landscape,
                output_dir=tmp_path,
            )
    assert "sk-test-apimodels" not in str(caught.value)


def test_wait_polls_until_completed():
    polls = [
        response({"code": 200, "data": {"taskId": "t1", "state": "processing"}}),
        response(
            {
                "code": 200,
                "data": {
                    "taskId": "t1",
                    "state": "completed",
                    "resultUrls": ["https://api.apimodels.app/files/t1.mp4"],
                },
            }
        ),
    ]
    settings = provider.video_settings()
    with patch.object(provider, "_request", side_effect=polls):
        url = provider._wait("t1", settings)
    assert url == "https://api.apimodels.app/files/t1.mp4"


def test_failed_remote_task_preserves_task_id(tmp_path):
    submit_resp = response({"code": 200, "data": {"taskId": "task-99"}})
    fail_resp = response(
        {"code": 200, "data": {"taskId": "task-99", "state": "failed", "failMsg": "upstream busy"}}
    )
    with patch.object(provider, "_request", side_effect=[submit_resp, fail_resp]):
        with pytest.raises(provider.ApimodelsVideoError) as caught:
            provider.generate_video(
                search_term="ocean waves",
                video_aspect=VideoAspect.landscape,
                output_dir=tmp_path,
            )
    assert caught.value.task_id == "task-99"


@pytest.mark.parametrize(
    "bad_url",
    [
        "http://api.apimodels.app/files/t1.mp4",
        "https://user:pass@api.apimodels.app/files/t1.mp4",
    ],
)
def test_download_refuses_unsafe_urls(bad_url):
    with pytest.raises(provider.ApimodelsVideoError, match="HTTPS URL"):
        provider._download_request("GET", bad_url)


def test_download_never_forwards_api_key(tmp_path):
    calls = []

    def fake_request(method, url, **kwargs):
        calls.append((url, kwargs.get("headers")))
        return response(content=b"fake-mp4-bytes")

    with (
        patch.object(provider, "_request", side_effect=fake_request),
        patch("app.services.material_upload._validate_video"),
        patch("moviepy.VideoFileClip") as mock_clip,
    ):
        clip_ctx = Mock()
        clip_ctx.duration = 5.0
        clip_ctx.size = (720, 1280)
        mock_clip.return_value.__enter__.return_value = clip_ctx

        dest, dur, w, h = provider.download_content(
            provider._download_request,
            provider="apimodels",
            task_id="t1",
            url="https://api.apimodels.app/files/t1.mp4",
            headers={},
            output_dir=tmp_path,
        )

    assert calls[0][1] == {}
    assert dest.exists()
    assert (dur, w, h) == (5.0, 720, 1280)


def test_material_entry_stops_on_coverage_and_validates_prompts_upfront(monkeypatch, tmp_path):
    submitted = []

    def fake_generate(*, search_term, video_aspect, output_dir, settings=None):
        submitted.append(search_term)
        return provider.MaterialInfo(
            provider="apimodels",
            url=str(tmp_path / f"{len(submitted)}.mp4"),
            duration=5.0,
            source_info={"provider": "apimodels", "search_term": search_term, "asset_id": f"id-{len(submitted)}"},
        )

    monkeypatch.setattr(provider, "generate_video", fake_generate)
    monkeypatch.setattr(material, "_persist_material_sources", Mock())
    monkeypatch.setattr(material.utils, "task_dir", lambda _: str(tmp_path))

    with pytest.raises(provider.ApimodelsVideoError, match="prompt"):
        material.download_videos(
            task_id="job",
            search_terms=["valid prompt", "x" * (provider.MAX_PROMPT_LENGTH + 1)],
            source="apimodels",
            audio_duration=7.0,
            max_clip_duration=5,
        )
    assert submitted == []

    paths = material.download_videos(
        task_id="job",
        search_terms=["clip one", "clip two", "clip three"],
        source="apimodels",
        audio_duration=7.0,
        max_clip_duration=5,
    )
    assert len(paths) == 2
    assert submitted == ["clip one", "clip two"]


def test_confirmed_charge_reaches_the_queued_task(monkeypatch):
    settings = provider.video_settings()
    other = provider.video_settings(
        {"apimodels_video_api_key": "sk-test-apimodels", "apimodels_video_model": "kling-4.0"}
    )
    params = VideoParams(video_subject="neon city", video_source="apimodels")
    enqueue, start, failed = Mock(), Mock(return_value={}), Mock(return_value={})
    monkeypatch.setattr(webui_task, "_active_submissions", {})
    monkeypatch.setattr(webui_task._task_manager, "add_task", enqueue)
    monkeypatch.setattr(webui_task.sm.state, "update_task", Mock())
    monkeypatch.setattr(webui_task.tm, "start", start)
    monkeypatch.setattr(webui_task.tm, "_mark_task_failed", failed)

    for task_id, confirmed, expected in (
        ("first", settings, "first"),
        ("duplicate", settings, "first"),
        ("other", other, "other"),
    ):
        assert (
            webui_task.submit_generation(
                task_id,
                params,
                capture_logs=False,
                apimodels_charge_signature=confirmed.charge_signature(),
            )
            == expected
        )

    monkeypatch.setattr(provider, "video_settings", lambda: settings)
    for item in enqueue.call_args_list:
        item.args[0](**item.kwargs)
    assert [item.kwargs["task_id"] for item in start.call_args_list] == ["first"]
    assert [item.args[:2] for item in failed.call_args_list] == [("other", "preflight")]


def test_pipeline_rejects_square_aspect_in_preflight(monkeypatch, tmp_path):
    params = VideoParams(
        video_subject="Neon city",
        video_source="apimodels",
        video_aspect=VideoAspect.square,
    )
    monkeypatch.setattr(task.sm, "state", task.sm.MemoryState())
    monkeypatch.setattr(task.utils, "task_dir", lambda _: str(tmp_path))
    result = task.start("apimodels-square-preflight", params, stop_at="materials")
    assert result["failed_stage"] == "preflight"
    assert "16:9 and 9:16" in result["error"]


def test_cli_requires_charge_confirmation():
    argv = ["--video-subject", "test", "--video-source", "apimodels"]
    with pytest.raises(SystemExit):
        cli.parse_args(argv)
    assert cli.parse_args([*argv, "--confirm-apimodels-charge"]).confirm_apimodels_charge
