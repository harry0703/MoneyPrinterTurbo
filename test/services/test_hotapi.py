"""HotAPI 的文本协议、异步视频任务和费用边界。"""

from unittest.mock import MagicMock, Mock, patch

import pytest
import requests
from openai.types.chat import ChatCompletion

import cli
from app.models.schema import VideoParams
from app.services import hotapi_video as provider
from app.services import llm, material, task


@pytest.mark.parametrize("content, finish, expected", [
    ("A paper boat.", "stop", "A paper boat."),
    ("", "stop", "empty text content"),
    ("A paper", "length", "cut off"),
])
def test_llm_defaults_and_response_validation(content, finish, expected):
    with patch.object(llm.openai_adapter, "OpenAI") as client:
        create = client.return_value.chat.completions.create
        create.return_value = ChatCompletion(
            id="test", created=1, model="qwen3.8-27b-spicy", object="chat.completion",
            choices=[{"index": 0, "finish_reason": finish, "message": {"role": "assistant", "content": content}}],
        )
        result = llm._generate_response(
            "story", app_config={"llm_provider": "hotapi", "hotapi_api_key": "fixture-key"},
        )
        assert client.call_args.kwargs["base_url"] == "https://api.hotapi.ai/v1"
        assert client.call_args.kwargs["api_key"] == "fixture-key"
        create.assert_called_once_with(model="qwen3.8-27b-spicy", messages=[{"role": "user", "content": "story"}])
        client.return_value.close.assert_called_once()
        assert expected in result
        assert result.startswith("Error:") == (not content or finish == "length")


def _response(code, **body):
    response = MagicMock(status_code=code)
    response.__enter__.return_value = response
    response.json.return_value = body
    return response


@pytest.fixture
def settings(monkeypatch):
    monkeypatch.delenv("HOTAPI_VIDEO_API_KEY", raising=False)
    monkeypatch.setattr(provider.time, "sleep", lambda _: None)
    return provider.video_settings({"hotapi_api_key": "fixture-key"})


def _generate(settings, tmp_path):
    return provider.generate_video(
        search_term="paper boat", video_aspect="9:16", output_dir=tmp_path,
        settings=settings, request_id="local-task:0",
    )


def test_video_key_precedence_and_preflight(monkeypatch, settings):
    assert settings.key == "fixture-key"
    assert "fixture-key" not in repr(settings)
    with pytest.raises(provider.HotAPIVideoError, match="API key"):
        provider.video_settings({})
    monkeypatch.setenv("HOTAPI_VIDEO_API_KEY", "environment")
    values = {"hotapi_api_key": "shared"}
    assert provider.get_api_key(values) == "environment"
    values["hotapi_video_api_key"] = "dedicated"
    assert provider.get_api_key(values) == "dedicated"
    with pytest.raises(provider.HotAPIVideoError, match="Unsupported"):
        provider.video_settings(dict(values, hotapi_video_model="missing"))
    with pytest.raises(provider.HotAPIVideoError, match="aspect"):
        provider.validate_aspect("3:1")


def test_queued_task_polls_only_existing_id_and_downloads_without_credentials(settings, tmp_path, monkeypatch):
    url = "https://cdn.example/video.mp4?signature=test-only-signature"
    responses = [
        _response(202, id="task_123", status="queued"),
        _response(429),
        _response(200, id="task_123", status="processing"),
        _response(200, id="task_123", status="succeeded", output={"assets": [
            {"type": "image", "url": "https://cdn.example/frame.png"},
            {"type": "video", "url": url},
        ]}),
    ]
    request = Mock(side_effect=responses)
    download = Mock(return_value=(tmp_path / "clip.mp4", 5.18, 480, 864))
    monkeypatch.setattr(provider, "_request", request)
    monkeypatch.setattr(provider, "download_content", download)
    item = _generate(settings, tmp_path)
    submit, *polls = request.call_args_list
    assert submit.args == ("POST", "https://api.hotapi.ai/v1/minimax-h3-spicy")
    assert submit.kwargs["json"] == {
        "prompt": "paper boat", "duration_seconds": 5, "ratio": "9:16", "resolution": "480p",
    }
    assert submit.kwargs["headers"]["Authorization"] == "Bearer fixture-key"
    assert submit.kwargs["headers"]["Idempotency-Key"]
    assert [poll.args for poll in polls] == [("GET", "https://api.hotapi.ai/v1/tasks/task_123")] * 3
    assert all(poll.kwargs["headers"] == {"Authorization": "Bearer fixture-key"} for poll in polls)
    assert all(response.__exit__.called for response in responses)
    assert download.call_args.kwargs["headers"] == {}
    assert download.call_args.kwargs["url"] == url
    assert item.duration == 5.18
    assert item.source_info["asset_id"] == "task_123"
    assert "test-only-signature" not in repr(item)


@pytest.mark.parametrize("response", [
    requests.Timeout("fixture-key"), _response(503), _response(202, id="invalid/id"),
    _response(402, error={"message": "fixture-key", "code": "insufficient_credits", "request_id": "req_123"}),
])
def test_ambiguous_or_rejected_submit_is_not_retried(settings, tmp_path, response):
    with patch.object(provider, "_request", side_effect=[response]) as request:
        with pytest.raises(provider.HotAPIVideoError) as exc:
            _generate(settings, tmp_path)
    assert request.call_count == 1
    assert "fixture-key" not in str(exc.value)
    if getattr(response, "status_code", None) == 402:
        assert "insufficient_credits" in str(exc.value) and "req_123" in str(exc.value)


@pytest.mark.parametrize("result", [
    _response(200, id="task_123", status="failed", error={"message": "fixture-key"}),
    _response(200, id="task_123", status="expired"),
    _response(200, id="task_123", status="cancelled"),
    _response(200, id="task_123", status="unknown"),
    _response(200, id="task_other", status="processing"),
    _response(401),
    _response(200, id="task_123", status="succeeded", output={"assets": [{"url": "http://example.invalid"}]}),
    _response(200, id="task_123", status="succeeded", output={"assets": [{"url": "https://example.invalid"}]}),
])
def test_failed_paid_task_retains_id_and_stops_further_purchases(settings, tmp_path, result, monkeypatch):
    monkeypatch.setattr(task.sm, "state", task.sm.MemoryState())
    monkeypatch.setattr(material.utils, "task_dir", lambda _: str(tmp_path))
    monkeypatch.setattr(material, "_persist_material_sources", Mock())
    with (
        patch.object(provider, "_request", side_effect=[
            _response(202, id="task_123", status="pending"), result,
        ]) as request,
        patch.object(provider, "download_content", side_effect=ValueError("sensitive-url")),
    ):
        assert task.get_video_materials(
            "local", VideoParams(video_subject="test", video_source="hotapi"),
            ["first", "second"], 10, hotapi_video_settings=settings,
        ) is None
    failure = task.sm.state.get_task("local")
    assert failure["hotapi_task_id"] == "task_123"
    assert "fixture-key" not in str(failure) and "sensitive-url" not in str(failure)
    assert [entry.args[0] for entry in request.call_args_list] == ["POST", "GET"]


def test_on_demand_replay_keys_and_prompt_preflight(monkeypatch, tmp_path, settings):
    settings = provider.video_settings({
        "hotapi_video_api_key": settings.key, "hotapi_video_model": "w3.0-spicy/text-to-video",
    })
    monkeypatch.setattr(material.utils, "task_dir", lambda _: str(tmp_path))
    monkeypatch.setattr(material, "_persist_material_sources", Mock())
    monkeypatch.setattr(provider, "download_content", Mock(return_value=(tmp_path / "clip.mp4", 4, 480, 480)))
    request = Mock(return_value=_response(
        200, id="task_123", status="succeeded", output={"assets": [{"url": "https://cdn.example/test.mp4"}]},
    ))
    monkeypatch.setattr(provider, "_request", request)
    args = dict(
        task_id="local", source="hotapi", video_aspect="1:1", hotapi_video_settings=settings,
        audio_duration=4, max_clip_duration=4, clip_speed=2,
    )
    with pytest.raises(provider.HotAPIVideoError, match="prompt"):
        material.download_videos(search_terms=["valid", "x" * 20001], **args)
    request.assert_not_called()
    for _ in range(2):
        assert len(material.download_videos(search_terms=["boat", "boat", "unused"], **args)) == 2
    keys = [entry.kwargs["headers"]["Idempotency-Key"] for entry in request.call_args_list]
    assert keys[:2] == keys[2:] and keys[0] != keys[1]
    assert request.call_args.kwargs["json"] == {
        "prompt": "boat", "duration_seconds": 4, "ratio": "1:1", "resolution": "480p", "generate_audio": False,
    }


def test_cli_charges_require_explicit_confirmation():
    args = ["--video-source", "hotapi", "--video-subject", "test"]
    with pytest.raises(SystemExit):
        cli.parse_args(args)
    assert cli.parse_args([*args, "--confirm-hotapi-charge"]).confirm_hotapi_charge


def test_batch_needs_global_confirmation(tmp_path):
    batch = tmp_path / "batch.json"
    batch.write_text('[{"video_subject":"boat","video_source":"hotapi"}]')
    args = ["--batch-file", str(batch), "--stop-at", "materials"]
    with pytest.raises(ValueError, match="--confirm-hotapi-charge"):
        cli._build_batch_tasks(cli.parse_args(args))
    assert cli._build_batch_tasks(cli.parse_args([*args, "--confirm-hotapi-charge"]))[0].video_source == "hotapi"


def test_poll_deadline_preserves_original_task_id(settings, tmp_path):
    with (
        patch.object(provider, "_request", return_value=_response(202, id="task_abc", status="queued")) as request,
        patch.object(provider.time, "monotonic", side_effect=[0, 0, settings.run_timeout]),
        pytest.raises(provider.HotAPIVideoError, match="timeout") as raised,
    ):
        _generate(settings, tmp_path)
    assert raised.value.task_id == "task_abc"
    request.assert_called_once()


def test_worker_deduplicates_only_identical_confirmed_settings(settings):
    from app.services import webui_task

    params = VideoParams(video_subject="boat", video_source="hotapi")
    other = provider.video_settings({"hotapi_video_api_key": "other-fixture"})
    with (
        patch.dict(webui_task._active_submissions, {}, clear=True),
        patch.object(webui_task._task_manager, "add_task") as enqueue,
        patch.object(webui_task.sm.state, "update_task") as state,
    ):
        for local_id, confirmed, expected in [
            ("first", settings, "first"), ("duplicate", settings, "first"), ("other", other, "other"),
        ]:
            assert webui_task.submit_generation(
                local_id, params, hotapi_video_settings=confirmed,
            ) == expected
    assert [c.kwargs["hotapi_video_settings"] for c in enqueue.call_args_list] == [settings, other]
    assert "fixture-key" not in repr(state.call_args_list)
    assert "other-fixture" not in repr(state.call_args_list)


def test_invalid_json_does_not_resubmit_or_follow_redirects(settings, tmp_path):
    response = _response(202)
    response.json.side_effect = ValueError("sensitive")
    with (
        patch.object(provider.requests, "post", return_value=response) as post,
        pytest.raises(provider.HotAPIVideoError, match="unconfirmed") as error,
    ):
        _generate(settings, tmp_path)
    assert post.call_count == 1 and not post.call_args.kwargs["allow_redirects"]
    assert response.__exit__.called
    assert "sensitive" not in str(error.value)


@pytest.mark.parametrize("interval", [30, 60])
def test_long_poll_interval_leaves_time_to_query_paid_task(settings, tmp_path, interval):
    settings = provider.video_settings({
        "hotapi_video_api_key": settings.key,
        "hotapi_video_poll_interval": interval,
        "hotapi_video_run_timeout": 30,
    })
    clock = Mock()
    clock.monotonic.return_value = 0

    def advance(seconds):
        clock.monotonic.return_value += seconds

    clock.sleep.side_effect = advance
    with (
        patch.object(provider, "time", clock),
        patch.object(provider, "_request", side_effect=[
            _response(202, id="task_123", status="queued"),
            _response(200, id="task_123", status="succeeded", output={
                "assets": [{"type": "video", "url": "https://cdn.example/test.mp4"}],
            }),
        ]) as request,
        patch.object(provider, "download_content", return_value=(tmp_path / "clip.mp4", 5, 480, 864)),
    ):
        assert _generate(settings, tmp_path).source_info["asset_id"] == "task_123"
    assert [call.args[0] for call in request.call_args_list] == ["POST", "GET"]
    assert 0 < clock.monotonic() < settings.run_timeout


def test_wrong_direction_stops_purchases_before_file_publication(settings, tmp_path, monkeypatch):
    import subprocess

    import imageio_ffmpeg

    clip = tmp_path / "portrait.mp4"
    subprocess.run([
        imageio_ffmpeg.get_ffmpeg_exe(), "-v", "error", "-f", "lavfi",
        "-i", "color=c=blue:s=36x64:d=5:r=4", "-c:v", "libx264", str(clip),
    ], check=True, capture_output=True)
    output_dir = tmp_path / "output"
    monkeypatch.setattr(material.utils, "task_dir", lambda _: str(output_dir))
    monkeypatch.setattr(material, "_persist_material_sources", Mock())
    task_response = _response(200, id="task_123", status="succeeded", output={
        "assets": [{"type": "video", "url": "https://cdn.example/test.mp4"}],
    })
    media = _response(200)
    media.iter_content.return_value = [clip.read_bytes()]
    with (
        patch.object(provider, "_request", side_effect=[task_response, media] * 2) as request,
        pytest.raises(provider.HotAPIVideoError, match="aspect") as error,
    ):
        material.download_videos(
            task_id="local", source="hotapi", video_aspect="16:9", search_terms=["first", "second"],
            audio_duration=9, max_clip_duration=5, hotapi_video_settings=settings,
        )
    assert error.value.task_id == "task_123"
    assert [call.args[0] for call in request.call_args_list] == ["POST", "GET"]
    assert not list(output_dir.iterdir())


@pytest.mark.parametrize(("terms", "expected"), [
    ("boat", (1, 1)), ("boat，lake, ,", (2, 2)), (["boat", "boat", " "], (2, 2)),
    ("", (4, 4)), ("one,two,three,four,five", (4, 4)),
])
def test_estimate_respects_explicit_prompt_count(terms, expected):
    from webui.features.material import video_providers as ui

    params = VideoParams(
        video_source="hotapi", video_subject="boat", video_script="A paper boat.",
        video_terms=terms, video_clip_duration=5, video_count=2,
    )
    with patch.object(ui.voice, "estimate_no_voice_duration", return_value=10):
        assert ui.estimate_paid_material_count(params, ui.VOICE_MODE_NONE, {}) == expected


def test_interrupted_poll_resumes_same_task_and_skips_last_frame(settings, tmp_path):
    video_url = "https://cdn.example/clip.mp4"
    with (
        patch.object(provider, "_request", side_effect=[
            _response(202, id="task_123", status="queued"),
            requests.Timeout(),
            _response(200, id="task_123", status="succeeded", output={"assets": [
                {"role": "last_frame", "url": "https://cdn.example/frame.png"},
                {"type": "video", "url": video_url},
            ]}),
        ]) as request,
        patch.object(provider, "download_content", return_value=(tmp_path / "clip.mp4", 5, 480, 864)) as download,
    ):
        _generate(settings, tmp_path)
    submit, retryable, resumed = request.call_args_list
    assert submit.args[0] == "POST"
    assert retryable.args == resumed.args == ("GET", f"{provider.BASE_URL}/tasks/task_123")
    assert download.call_args.kwargs["url"] == video_url
