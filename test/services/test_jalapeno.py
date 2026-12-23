"""验证 Jalapeno 的 LLM 请求、Seedance 接入配置与付费任务边界。"""

import json
from types import SimpleNamespace
from unittest.mock import patch

import httpx
from openai import OpenAI
import pytest
import requests

import cli
from app.config import config
from app.models.llm_provider import get_llm_provider
from app.models.schema import MaterialInfo, VideoParams
from app.providers.llm.adapters import openai as openai_adapter
from app.services import jalapeno_video as provider, llm, material, state, task
from app.services import volcengine_seedance as seedance


@pytest.fixture(autouse=True)
def isolated_config(monkeypatch):
    monkeypatch.setattr(config, "app", {"jalapeno_api_key": "shared-test-key"})
    monkeypatch.setattr(config, "proxy", {})
    monkeypatch.setenv("JALAPENO_VIDEO_API_KEY", "")
    monkeypatch.setattr(state, "state", state.MemoryState())


@pytest.mark.parametrize(
    "base,model,expected_url,expected_model",
    [
        (
            "",
            "",
            "https://api.jalapeno-cloud.ai/v1/chat/completions",
            "DeepSeek-V4.1-Flash-1214",
        ),
        (
            "https://custom.example/v1",
            "custom-model",
            "https://custom.example/v1/chat/completions",
            "custom-model",
        ),
    ],
)
def test_llm_uses_real_sdk_and_provider_defaults(
    base, model, expected_url, expected_model
):
    received = []

    def respond(request):
        received.append(request)
        return httpx.Response(
            200,
            json={
                "id": "test",
                "object": "chat.completion",
                "created": 0,
                "model": expected_model,
                "choices": [
                    {
                        "index": 0,
                        "message": {"role": "assistant", "content": "测试成功"},
                        "finish_reason": "stop",
                    }
                ],
            },
        )

    def client(**kwargs):
        return OpenAI(
            **kwargs, http_client=httpx.Client(transport=httpx.MockTransport(respond))
        )

    settings = dict(
        config.app,
        llm_provider="jalapeno",
        jalapeno_base_url=base,
        jalapeno_model_name=model,
    )
    with patch.object(openai_adapter, "OpenAI", client):
        assert llm._generate_response("测试", app_config=settings) == "测试成功"
    assert len(received) == 1
    assert str(received[0].url) == expected_url
    assert received[0].headers["Authorization"] == "Bearer shared-test-key"
    assert json.loads(received[0].content)["model"] == expected_model
    spec = get_llm_provider("jalapeno")
    assert spec.api_key_url == provider.CAMPAIGN_URL
    assert spec.model_docs_url == provider.MODELS_URL


@pytest.mark.parametrize(
    "dedicated,environment,shared,expected",
    [
        ("video", "environment", "shared", "video"),
        ("", "environment", "shared", "environment"),
        ("", "", "shared", "shared"),
        (" ", "", " ", ""),
    ],
)
def test_video_key_precedence_and_independent_llm_selection(
    monkeypatch, dedicated, environment, shared, expected
):
    monkeypatch.setenv("JALAPENO_VIDEO_API_KEY", environment)
    values = {
        "llm_provider": "openai",
        "openai_api_key": "unrelated",
        "infistar_api_key": "unrelated",
        "jalapeno_video_api_key": dedicated,
        "jalapeno_api_key": shared,
    }
    assert provider.get_api_key(values) == expected
    assert provider.is_enabled(values) == bool(expected)


@pytest.mark.parametrize(
    "base",
    [
        provider.DEFAULT_BASE_URL,
        provider.DEFAULT_BASE_URL + "/",
        provider.DEFAULT_BASE_URL + provider.TASKS_PATH + "/",
    ],
)
def test_base_url_accepts_prefix_and_full_task_endpoint(base):
    endpoint = provider.endpoint(dict(config.app, jalapeno_video_base_url=base))
    assert endpoint.tasks_url == provider.DEFAULT_BASE_URL + provider.TASKS_PATH
    assert endpoint.model == "MiniMax-H3"
    assert endpoint.resolution == "1080p"
    assert "shared-test-key" not in repr(endpoint)


@pytest.mark.parametrize(
    "base",
    [
        "ftp://example.com",
        "   ",
        "/",
        "https://[bad/api/v3",
        "https://example.com:bad/api/v3",
        "https://user:password@example.com/api/v3",
        "https://example.com/api/v3?token=secret",
        "https://example.com/api/v3#fragment",
    ],
)
def test_invalid_endpoint_fails_before_audio_or_paid_submission(base):
    config.app["jalapeno_video_base_url"] = base
    params = VideoParams(
        video_subject="test",
        video_script="Ready.",
        video_source="jalapeno",
        subtitle_enabled=False,
    )
    with (
        patch.object(task, "generate_audio") as audio,
        patch.object(seedance.requests, "post") as submit,
    ):
        task.start("jalapeno-invalid-endpoint", params)
    audio.assert_not_called()
    submit.assert_not_called()
    assert (
        state.state.get_task("jalapeno-invalid-endpoint")["failed_stage"] == "preflight"
    )


@pytest.mark.parametrize(
    ("model", "base"),
    [
        ("MiniMax-H3", provider.SEEDANCE_BASE_URL),
        (provider.SEEDANCE_MODEL, provider.DEFAULT_BASE_URL),
        ("   ", provider.DEFAULT_BASE_URL),
        ("HappyWan", provider.DEFAULT_BASE_URL),
        ("MiniMax-H3", provider.HAPPYWAN_BASE_URL + provider.HAPPYWAN_PATH),
        (provider.SEEDANCE_MODEL, provider.HAPPYWAN_BASE_URL),
    ],
)
def test_invalid_model_and_endpoint_pair_cannot_submit(model, base):
    config.app.update(jalapeno_video_model=model, jalapeno_video_base_url=base)
    with (
        patch.object(seedance.requests, "post") as submit,
        pytest.raises(provider.JalapenoVideoError),
    ):
        provider.generate_videos("river", 5)
    submit.assert_not_called()


def response(body, status=200):
    return SimpleNamespace(status_code=status, json=lambda: body)


@pytest.mark.parametrize(
    ("requested", "expected", "resolution"),
    [(2, 4, "480p"), (2, 4, "1080p"), (3, 4, "720p"), (4, 4, "1080p"), (5, 5, "1080p")],
)
def test_video_request_uses_explicit_endpoint_without_mutating_ark_config(
    requested, expected, resolution
):
    config.app.update(
        {
            "jalapeno_video_api_key": "video-only",
            "jalapeno_video_model": "Doubao-Seedance-2-5-260628",
            "jalapeno_video_resolution": resolution,
            "volcengine_seedance_api_key": "ark-only",
            "volcengine_seedance_model": "original-ark-model",
            "jalapeno_video_poll_interval": 1,
        }
    )
    before = dict(config.app)
    with (
        patch.object(
            seedance.requests, "post", return_value=response({"id": "jala-1"})
        ) as submit,
        patch.object(
            seedance.requests,
            "get",
            return_value=response(
                {
                    "status": "succeeded",
                    "content": {"video_url": "https://cdn.example/1.mp4"},
                }
            ),
        ) as poll,
    ):
        items = provider.generate_videos("sunrise", requested, "16:9")
    assert config.app == before
    assert submit.call_count == 1
    assert submit.call_args.args[0] == (
        "https://api.jalapeno-cloud.ai/api/v3/contents/generations/tasks"
    )
    assert submit.call_args.kwargs["headers"]["Authorization"] == "Bearer video-only"
    assert submit.call_args.kwargs["json"] == {
        "model": "Doubao-Seedance-2-5-260628",
        "content": [{"type": "text", "text": "sunrise"}],
        "duration": expected,
        "resolution": resolution,
        "ratio": "16:9",
        "watermark": False,
        "generate_audio": False,
    }
    assert poll.call_args.args[0].endswith("/tasks/jala-1")
    assert items[0].provider == "jalapeno"
    assert items[0].source_info["provider"] == "jalapeno"


@pytest.mark.parametrize(
    ("model", "minimum"),
    [("", 4), (provider.SEEDANCE_MODEL.lower(), 4), ("Doubao-Seedance-2-0-260128", 2)],
)
def test_seedance_minimum_depends_on_resolved_model(model, minimum):
    config.app.update(
        jalapeno_video_base_url=provider.SEEDANCE_BASE_URL, jalapeno_video_model=model
    )
    assert provider.endpoint().min_duration == minimum


@pytest.mark.parametrize("status", [301, 408, 500, 503])
def test_uncertain_submission_does_not_retry_or_poll(status):
    with (
        patch.object(
            seedance.requests, "post", return_value=response({}, status)
        ) as submit,
        patch.object(seedance.requests, "get") as poll,
    ):
        with pytest.raises(seedance.VolcEngineSeedanceUnconfirmedTaskError):
            provider.generate_videos("river", 5)
    assert submit.call_count == 1
    poll.assert_not_called()


def test_submit_timeout_does_not_retry():
    with patch.object(
        seedance.requests, "post", side_effect=requests.Timeout()
    ) as submit:
        with pytest.raises(seedance.VolcEngineSeedanceUnconfirmedTaskError):
            provider.generate_videos("river", 5)
    assert submit.call_count == 1


@pytest.mark.parametrize("base", [
    "https://api.jalapeno-cloud.ai/api/v3",
    "https://gateway.example/api/v3/contents/generations/tasks/",
])
@pytest.mark.parametrize("status", [404, 429])
def test_transient_poll_failure_reuses_the_same_paid_task(base, status):
    config.app["jalapeno_video_base_url"] = base
    assert provider.endpoint().model == provider.SEEDANCE_MODEL
    with (
        patch.object(
            seedance.requests, "post", return_value=response({"id": "jala-retry"})
        ) as submit,
        patch.object(
            seedance.requests,
            "get",
            side_effect=[
                response({}, status),
                response(
                    {
                        "status": "succeeded",
                        "content": {"video_url": "https://cdn.example/result.mp4"},
                    }
                ),
            ],
        ) as poll,
        patch.object(seedance.time, "sleep"),
    ):
        provider.generate_videos("river", 5)
    assert submit.call_count == 1
    assert poll.call_count == 2
    assert all(call.args[0].endswith("/jala-retry") for call in poll.call_args_list)


@pytest.mark.parametrize(
    ("model", "already_visible", "expected_queries"),
    [
        (provider.SEEDANCE_MODEL, False, seedance.MAX_POLL_RETRIES + 1),
        (provider.SEEDANCE_MODEL, True, 2),
        ("Doubao-Seedance-2-0-260128", False, 1),
    ],
)
def test_missing_seedance_task_preserves_receipt_without_resubmission(
    model, already_visible, expected_queries
):
    config.app["jalapeno_video_model"] = model
    replies = [response({"status": "running"})] if already_visible else []
    replies.extend([response({}, 404)] * (seedance.MAX_POLL_RETRIES + 1))
    with (
        patch.object(seedance.requests, "post", return_value=response({"id": "jala-id"})) as submit,
        patch.object(seedance.requests, "get", side_effect=replies) as poll,
        patch.object(seedance.time, "sleep"),
        pytest.raises(seedance.VolcEngineSeedanceUnconfirmedTaskError) as error,
    ):
        provider.generate_videos("river", 2)
    submit.assert_called_once()
    assert error.value.task_id == "jala-id"
    assert poll.call_count == expected_queries
    assert all(call.args[0].endswith("/jala-id") for call in poll.call_args_list)


@pytest.mark.parametrize("model,base", [
    ("HappyWan", ""),
    ("happywan", provider.HAPPYWAN_BASE_URL),
    ("", provider.HAPPYWAN_BASE_URL + provider.HAPPYWAN_PATH + "/"),
])
def test_happywan_uses_async_submission_and_polls_original_task(model, base):
    config.app.update(jalapeno_video_model=model, jalapeno_video_base_url=base)
    with (
        patch.object(seedance.requests, "post", return_value=response(
            {"output": {"task_id": "wan+1", "task_status": "PENDING"}}
        )) as submit,
        patch.object(seedance.requests, "get", side_effect=[
            response({}, 429),
            response({"output": {"task_id": "wan+1", "task_status": "SUCCEEDED",
                                 "video_url": "https://cdn.example/video.mp4"}}),
        ]) as poll,
        patch.object(seedance.time, "sleep"),
    ):
        items = provider.generate_videos("river", 5, "16:9")
    assert submit.call_count == 1
    assert submit.call_args.args[0] == (
        "https://api.jalapeno-cloud.ai/api/v1/services/aigc/video-generation/video-synthesis"
    )
    assert submit.call_args.kwargs["headers"]["X-DashScope-Async"] == "enable"
    assert submit.call_args.kwargs["allow_redirects"] is False
    assert submit.call_args.kwargs["json"] == {
        "model": "happywan", "input": {"prompt": "river"},
        "parameters": {"resolution": "1080P", "duration": 5, "ratio": "16:9",
                       "reference_task_type": "auto", "audio": False},
    }
    assert poll.call_count == 2
    for call in poll.call_args_list:
        assert call.args[0] == "https://api.jalapeno-cloud.ai/api/v1/tasks/wan%2B1"
        assert "X-DashScope-Async" not in call.kwargs["headers"]
    assert items[0].source_info["asset_id"] == "wan+1"
    assert items[0].url == "https://cdn.example/video.mp4"


def test_minimax_uses_one_paid_submission_and_polls_the_same_model():
    with (
        patch.object(seedance.requests, "post", return_value=response(
            {"output": {"task_id": "test+1"}}
        )) as submit,
        patch.object(seedance.requests, "get", side_effect=[
            response({}, 429),
            response({"output": {"task_id": "test+1", "task_status": "RUNNING"}}),
            response({"output": {"task_id": "test+1", "task_status": "SUCCEEDED",
                                 "video_url": "https://cdn.example/result.mp4"}}),
        ]) as poll,
        patch.object(seedance.time, "sleep"),
    ):
        items = provider.generate_videos("river", 2, "16:9")
    assert submit.call_count == 1
    assert submit.call_args.args[0] == "https://api.jalapeno-cloud.ai/v2/video_generation"
    assert submit.call_args.kwargs["allow_redirects"] is False
    assert submit.call_args.kwargs["json"] == {
        "model": "MiniMax-H3", "resolution": "1080P", "duration": 4,
        "ratio": "16:9", "generate_audio": False,
        "content": [{"type": "text", "text": "river"}],
    }
    assert poll.call_count == 3
    assert all(call.args[0] == (
        "https://api.jalapeno-cloud.ai/v2/query/video_generation"
        "?task_id=test%2B1&filter.model=MiniMax-H3"
    ) for call in poll.call_args_list)
    assert items[0].url == "https://cdn.example/result.mp4"
    assert items[0].source_info["asset_id"] == "test+1"


def test_minimax_matches_original_id_in_query_results():
    other = {
        "id": "other", "status": "succeeded",
        "content": {"url": "https://cdn.example/other.mp4"},
    }
    current = {"id": "original", "model": "MiniMax-H3", "status": "running"}
    completed = dict(current, status="succeeded", content={"url": "https://cdn.example/clip.mp4"})
    with (
        patch.object(seedance.requests, "post", return_value=response(
            {"task_id": "original"}
        )) as submit,
        patch.object(seedance.requests, "get", side_effect=[
            response({"items": [other, current], "total": 2}),
            response({"items": [completed], "total": 1}),
        ]) as poll,
        patch.object(seedance.time, "sleep"),
    ):
        items = provider.generate_videos("river", 4, "16:9")
    assert submit.call_count == 1
    assert poll.call_count == 2
    assert items[0].source_info["asset_id"] == "original"
    assert items[0].url == "https://cdn.example/clip.mp4"


@pytest.mark.parametrize("body", [
    {"task": {"id": "wrong", "status": "succeeded",
              "content": {"url": "https://cdn.example/wrong.mp4"}}},
    {"output": None}, {"task": {"status": "unknown"}},
    {"items": None}, {"items": []},
    {"items": [{"id": "other", "status": "succeeded",
                "video_url": "https://cdn.example/wrong.mp4"}], "total": 1},
])
def test_minimax_uncertain_poll_keeps_original_receipt(body):
    with (
        patch.object(seedance.requests, "post", return_value=response(
            {"task_id": "confirmed"}
        )) as submit,
        patch.object(seedance.requests, "get", return_value=response(body)),
        pytest.raises(seedance.VolcEngineSeedanceUnconfirmedTaskError) as error,
    ):
        provider.generate_videos("river", 5)
    assert submit.call_count == 1
    assert error.value.task_id == "confirmed"


def test_materials_stop_after_covering_audio_and_keep_provider_identity(tmp_path):
    item = MaterialInfo(
        provider="jalapeno",
        url="https://cdn.example/clip.mp4",
        duration=5,
        source_info={"provider": "jalapeno", "asset_id": "jala-paid"},
    )
    with (
        patch.object(provider, "generate_videos", return_value=[item]) as generate,
        patch.object(
            material,
            "_save_generated_video_with_retry",
            return_value=str(tmp_path / "clip.mp4"),
        ) as download,
        patch.object(material, "VideoFileClip") as media,
    ):
        media.return_value.__enter__.return_value = SimpleNamespace(
            duration=5.04, size=(854, 480)
        )
        paths = material.download_videos(
            "jala-demand",
            ["first", "unused"],
            source="jalapeno",
            audio_duration=4,
            max_clip_duration=5,
        )
    assert len(paths) == 1
    assert generate.call_count == 1
    assert download.call_args.args[-1] == "jalapeno"
    assert item.duration == 5.04
    assert item.source_info["rendition"] == {"width": 854, "height": 480}


def test_failure_state_preserves_jalapeno_task_id():
    params = VideoParams(
        video_subject="test", video_script="Ready.", video_source="jalapeno"
    )
    error = seedance.VolcEngineSeedanceUnconfirmedTaskError(
        "still running", task_id="jala-known"
    )
    with patch.object(material, "download_videos", side_effect=error):
        assert task.get_video_materials("jala-failed", params, ["river"], 4) is None
    assert state.state.get_task("jala-failed")["jalapeno_task_id"] == "jala-known"


def test_cli_requires_explicit_charge_confirmation():
    with pytest.raises(SystemExit):
        cli.parse_args(["--video-subject", "test", "--video-source", "jalapeno"])
    args = cli.parse_args(
        [
            "--video-subject",
            "test",
            "--video-source",
            "jalapeno",
            "--confirm-jalapeno-charge",
        ]
    )
    assert cli.build_video_params(args).video_source == "jalapeno"
    assert args.confirm_jalapeno_charge


def test_unreadable_paid_video_stops_without_submitting_the_next_clip(tmp_path):
    item = MaterialInfo(
        provider="jalapeno",
        url="https://cdn.example/clip.mp4",
        duration=5,
        source_info={"provider": "jalapeno", "asset_id": "jala-paid"},
    )
    with (
        patch.object(provider, "generate_videos", return_value=[item]) as generate,
        patch.object(
            material,
            "_save_generated_video_with_retry",
            return_value=str(tmp_path / "clip.mp4"),
        ),
        patch.object(
            material, "VideoFileClip", side_effect=OSError("cannot read media")
        ),
    ):
        with pytest.raises(seedance.VolcEngineSeedanceDownloadError) as error:
            material.download_videos(
                "jala-unreadable",
                ["first", "unused"],
                source="jalapeno",
                audio_duration=10,
                max_clip_duration=5,
            )
    assert error.value.task_id == "jala-paid"
    assert generate.call_count == 1


def test_batch_jalapeno_requires_global_charge_confirmation(tmp_path):
    manifest = tmp_path / "tasks.json"
    manifest.write_text(
        json.dumps([{"video_subject": "river", "video_source": "jalapeno"}])
    )
    args = cli.parse_args(["--batch-file", str(manifest)])
    with pytest.raises(ValueError, match="confirm-jalapeno-charge"):
        cli._build_batch_tasks(args)
    args = cli.parse_args(["--batch-file", str(manifest), "--confirm-jalapeno-charge"])
    assert cli._build_batch_tasks(args)[0].video_source == "jalapeno"


def test_queued_webui_video_keeps_the_confirmed_endpoint():
    """真实队列延后执行：后续表单变化不能替换已确认的计费配置。"""
    from app.controllers.manager.memory_manager import InMemoryTaskManager
    from app.services import webui_task

    manager = InMemoryTaskManager(max_concurrent_tasks=0)
    config.app.update(
        jalapeno_video_api_key="confirmed-key",
        jalapeno_video_model=provider.DEFAULT_MODEL,
        jalapeno_video_resolution="480p",
    )
    expected = provider.endpoint()
    observed = []

    def execute(**kwargs):
        observed.append(kwargs.get("jalapeno_video_endpoint") or provider.endpoint())
        return {"videos": []}

    with (
        patch.object(webui_task, "_task_manager", manager),
        patch.object(webui_task.tm, "start", side_effect=execute),
    ):
        webui_task.submit_generation(
            "jalapeno-queued",
            VideoParams(video_subject="river", video_source="jalapeno"),
            capture_logs=False,
        )
        assert manager.queue_size() == 1
        config.app.update(
            jalapeno_video_api_key="later-key",
            jalapeno_video_model="later-model",
            jalapeno_video_resolution="1080p",
        )
        queued = manager.dequeue()
        queued["func"](**queued["kwargs"])
    assert observed == [expected]


@pytest.mark.parametrize("confirmed_before_queue", [False, True])
def test_pipeline_uses_one_endpoint_after_configuration_changes(
    tmp_path, confirmed_before_queue
):
    """覆盖预检、配音、素材下载到实际 HTTP 参数，防止中途重新读取全局配置。"""
    config.app.update(jalapeno_video_api_key="confirmed-key", jalapeno_video_resolution="480p")
    confirmed = provider.endpoint() if confirmed_before_queue else None
    params = VideoParams(
        video_subject="river",
        video_script="A peaceful river.",
        video_terms=["river"],
        video_source="jalapeno",
        subtitle_enabled=False,
        bgm_type="",
    )

    def change_configuration(*_args, **_kwargs):
        config.app.update(
            jalapeno_video_api_key="later-key",
            jalapeno_video_model="later-model",
            jalapeno_video_base_url="https://later.example/api/v3",
            jalapeno_video_resolution="1080p",
        )
        return str(tmp_path / "audio.mp3"), 4, None

    if confirmed_before_queue:
        change_configuration()
    with (
        patch.object(task, "generate_audio", side_effect=change_configuration),
        patch.object(task.utils, "check_ffmpeg_ready", return_value=True),
        patch.object(
            seedance.requests, "post", return_value=response({"output": {"task_id": "paid-confirmed"}})
        ) as submit,
        patch.object(
            seedance.requests,
            "get",
            return_value=response(
                {
                    "task": {"status": "succeeded", "id": "paid-confirmed",
                             "content": {"url": "https://cdn.example/clip.mp4"}},
                }
            ),
        ),
        patch.object(
            material,
            "_save_generated_video_with_retry",
            return_value=str(tmp_path / "clip.mp4"),
        ),
        patch.object(material, "VideoFileClip") as media,
    ):
        media.return_value.__enter__.return_value = SimpleNamespace(
            duration=5.04, size=(854, 480)
        )
        result = task.start(
            "jalapeno-frozen-pipeline",
            params,
            stop_at="materials",
            jalapeno_video_endpoint=confirmed,
        )
    assert result == {"materials": [str(tmp_path / "clip.mp4")]}
    assert submit.call_count == 1
    assert submit.call_args.args[0] == provider.DEFAULT_TASKS_URL
    assert submit.call_args.kwargs["headers"]["Authorization"] == "Bearer confirmed-key"
    assert submit.call_args.kwargs["json"]["model"] == provider.DEFAULT_MODEL
    assert submit.call_args.kwargs["json"]["resolution"] == "480P"
    assert config.app["jalapeno_video_api_key"] == "later-key"
    assert "confirmed-key" not in json.dumps(
        state.state.get_task("jalapeno-frozen-pipeline")
    )
