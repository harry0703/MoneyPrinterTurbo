"""Tests for APIMODELS (apimodels.app) asynchronous Kling / Wan / Grok video provider."""

from types import SimpleNamespace
from unittest.mock import Mock, patch

import pytest

from app.config import config
from app.models.schema import VideoAspect
from app.services import apimodels_video as provider


@pytest.fixture(autouse=True)
def isolated_config(monkeypatch):
    monkeypatch.setattr(config, "app", {"apimodels_video_api_key": "sk-test-apimodels"})
    monkeypatch.setattr(config, "proxy", {})
    monkeypatch.setenv("APIMODELS_VIDEO_API_KEY", "")
    monkeypatch.setenv("APIMODELS_API_KEY", "")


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
    config.app.update({"openai_api_key": "other-key"})
    assert not provider.is_enabled()
    monkeypatch.setenv("APIMODELS_VIDEO_API_KEY", "env-video-key")
    assert provider.get_api_key() == "env-video-key"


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
    with (
        patch.object(
            provider,
            "_request",
            return_value=response({"code": 200, "data": {"taskId": "task-kling-1"}}),
        ) as send,
        patch.object(
            provider,
            "_wait",
            return_value="https://r2.apimodels.app/videos/task-kling-1.mp4",
        ),
        patch.object(
            provider,
            "_download",
            return_value=(tmp_path / "video.mp4", 5.0, 720, 1280),
        ),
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


def test_wait_polls_until_completed():
    polls = [
        response({"code": 200, "data": {"taskId": "t1", "state": "processing"}}),
        response(
            {
                "code": 200,
                "data": {
                    "taskId": "t1",
                    "state": "completed",
                    "resultUrls": ["https://r2.apimodels.app/videos/t1.mp4"],
                },
            }
        ),
    ]
    config.app["apimodels_video_poll_interval"] = 0.01
    with patch.object(provider, "_request", side_effect=polls):
        url = provider._wait(
            "t1", "https://api.apimodels.app/v1", {"Authorization": "Bearer sk"}, "sk"
        )
    assert url == "https://r2.apimodels.app/videos/t1.mp4"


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

        dest, dur, w, h = provider._download(
            "https://r2.apimodels.app/videos/t1.mp4", "t1", tmp_path
        )

    assert calls[0][1] == {}
    assert dest.exists()
    assert (dur, w, h) == (5.0, 720, 1280)
