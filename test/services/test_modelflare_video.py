"""验证 Modelflare 视频入口、异步任务和付费提交边界。"""

import json
import subprocess
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Thread
from unittest.mock import Mock

import imageio_ffmpeg
import pytest
import requests

import cli
from app.config import config
from app.models.schema import MaterialInfo, TaskVideoRequest, VideoAspect
from app.services import material, modelflare_video as provider


@pytest.fixture(autouse=True)
def isolate_settings(monkeypatch):
    monkeypatch.setattr(config, "app", {"modelflare_video_api_key": "synthetic-key"})
    monkeypatch.setattr(config, "proxy", {})
    monkeypatch.delenv("MODELFLARE_VIDEO_API_KEY", raising=False)


def test_video_key_priority(monkeypatch):
    monkeypatch.setenv("MODELFLARE_VIDEO_API_KEY", "environment-key")
    assert provider.get_api_key() == "synthetic-key"
    settings = {"modelflare_api_key": "shared-media-key", "llm_provider": "openai"}
    assert provider.get_api_key(settings) == "environment-key"
    monkeypatch.delenv("MODELFLARE_VIDEO_API_KEY")
    assert provider.get_api_key(settings) == "shared-media-key"
    assert "shared-media-key" not in repr(provider.video_settings(settings))


@pytest.mark.parametrize(
    ("model", "expected"),
    [
        ("seedance-2.0-mini", {
            "content": [{"type": "text", "text": "a kite"}],
            "duration": 4, "resolution": "480p", "ratio": "9:16", "generate_audio": False,
        }),
        ("MiniMax-H3", {
            "content": [{"type": "text", "text": "a kite"}],
            "duration": 5, "resolution": "768P", "ratio": "9:16",
        }),
        ("wan3.0-video-prime", {
            "input": {"prompt": "a kite"},
            "parameters": {"duration": 5, "resolution": "720P", "ratio": "9:16",
                           "prompt_extend": False, "audio": False},
        }),
        ("wan2.7-t2v", {
            "input": {"prompt": "a kite"},
            "parameters": {"duration": 5, "resolution": "720P", "ratio": "9:16", "prompt_extend": False},
        }),
        ("happyhorse-1.1-t2v", {
            "input": {"prompt": "a kite"},
            "parameters": {"duration": 5, "resolution": "720P", "ratio": "9:16"},
        }),
        ("kling-3.0-omni", {
            "model_name": "kling-3.0-omni", "prompt": "a kite", "duration": "5",
            "mode": "std", "aspect_ratio": "9:16", "sound": "off",
        }),
        ("kling-3.0-turbo", {
            "contents": [{"type": "prompt", "text": "a kite"}],
            "settings": {"duration": 5, "resolution": "720p", "aspect_ratio": "9:16"},
        }),
    ],
)
def test_video_payload_by_model_family(model, expected):
    identity = {} if "model_name" in expected else {"model": model}
    assert provider.build_payload(model, "a kite", VideoAspect.portrait) == {**identity, **expected}


def test_material_entry_submits_once_polls_and_downloads_real_video(monkeypatch, tmp_path):
    clip = tmp_path / "fixture.mp4"
    subprocess.run(
        [
            imageio_ffmpeg.get_ffmpeg_exe(), "-v", "error", "-f", "lavfi",
            "-i", "color=c=blue:s=64x36:d=4:r=4", "-c:v", "libx264", str(clip),
        ],
        check=True, capture_output=True,
    )
    requests_seen = []
    replies = iter([
        (202, {"task_id": "video-test-1"}),
        (200, {"status": "submitted"}),
        (200, {"status": "queued"}),
        (503, {"error": {"code": "upstream_unavailable"}}),
        (200, {"status": "in_progress"}),
        (200, {"status": "completed"}),
        (503, {}),
        (200, clip.read_bytes()),
    ])

    class Handler(BaseHTTPRequestHandler):
        def reply(self):
            length = int(self.headers.get("Content-Length", 0))
            body = json.loads(self.rfile.read(length)) if length else None
            requests_seen.append((self.command, self.path, self.headers.get("Authorization"), body))
            status, value = next(replies, (500, {}))
            if isinstance(value, bytes):
                mime, data = "video/mp4", value
            else:
                mime, data = "application/json", json.dumps(value).encode()
            self.send_response(status)
            self.send_header("Content-Type", mime)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        do_GET = do_POST = reply

    download_dir = tmp_path / "output"
    persist = Mock()
    monkeypatch.setattr(material.utils, "task_dir", lambda _: str(download_dir))
    monkeypatch.setattr(material, "_persist_material_sources", persist)
    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        config.app.update({
            "modelflare_video_base_url": f"http://127.0.0.1:{server.server_port}/v1",
            "modelflare_video_poll_interval": 1,
        })
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            paths = material.download_videos(
                task_id="local-test", source="modelflare",
                search_terms=["a kite", "do not submit"], video_aspect=VideoAspect.landscape,
                audio_duration=2.5, max_clip_duration=4,
            )
        finally:
            server.shutdown()
            thread.join(timeout=5)

    task_url = "/v1/videos/video-test-1"
    assert [(method, path) for method, path, _, _ in requests_seen] == [
        ("POST", "/v1/videos"), *[("GET", task_url)] * 5, *[("GET", task_url + "/content")] * 2,
    ]
    assert all(auth == "Bearer synthetic-key" for _, _, auth, _ in requests_seen)
    assert requests_seen[0][3] == provider.build_payload(
        provider.DEFAULT_MODEL, "a kite", VideoAspect.landscape,
    )
    assert len(paths) == 1 and Path(paths[0]).read_bytes() == clip.read_bytes()
    assert not list(download_dir.glob("*.part"))
    assert "video-test-1" in str(persist.call_args.args[1])


def test_ambiguous_paid_submission_stops_material_pipeline(monkeypatch, tmp_path):
    response = requests.Response()
    response.status_code = 503
    response._content = json.dumps({
        "task_id": "check-in-console",
        "error": {"message": "unavailable for synthetic-key"},
    }).encode()
    response._content_consumed = True
    send = Mock(return_value=response)
    monkeypatch.setattr(provider, "_request", send)
    monkeypatch.setattr(material.utils, "task_dir", lambda _: str(tmp_path))
    monkeypatch.setattr(material, "_persist_material_sources", Mock())

    with pytest.raises(provider.ModelflareVideoError, match="HTTP 503") as caught:
        material.download_videos(
            task_id="test", source="modelflare", search_terms=["one", "two"],
            video_aspect=VideoAspect.landscape, audio_duration=9, max_clip_duration=4,
        )

    assert caught.value.task_id == "check-in-console"
    assert "synthetic-key" not in str(caught.value)
    assert send.call_count == 1 and send.call_args.args[0] == "POST"
    assert not list(tmp_path.iterdir())


def test_cli_requires_charge_confirmation():
    argv = ["--video-subject", "test", "--video-source", "modelflare"]
    with pytest.raises(SystemExit):
        cli.parse_args(argv)
    assert cli.parse_args([*argv, "--confirm-modelflare-charge"]).confirm_modelflare_charge


@pytest.mark.parametrize(("speed", "orders"), [(None, 1), (3.0, 2)])
def test_paid_materials_use_the_same_speed_as_the_renderer(monkeypatch, tmp_path, speed, orders):
    params = TaskVideoRequest(video_subject="test", video_source="modelflare", video_clip_speed=speed)
    generate = Mock(side_effect=[
        MaterialInfo(provider="modelflare", url=str(tmp_path / f"clip-{i}.mp4"), duration=5)
        for i in range(3)
    ])
    monkeypatch.setattr(provider, "generate_video", generate)
    monkeypatch.setattr(material.utils, "task_dir", lambda _: str(tmp_path))
    monkeypatch.setattr(material, "_persist_material_sources", Mock())
    paths = material.download_videos(
        task_id="test", source=params.video_source, search_terms=["one", "two", "three"],
        video_aspect=params.video_aspect, audio_duration=4.5, max_clip_duration=5,
        clip_speed=params.video_clip_speed,
    )
    assert generate.call_count == len(paths) == orders
