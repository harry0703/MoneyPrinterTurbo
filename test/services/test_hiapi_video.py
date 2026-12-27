from unittest.mock import MagicMock, Mock, call

import pytest
import requests

import cli
from app.models.schema import VideoParams
from app.services import hiapi_video as provider
from app.services import material, task


def _response(status, data=None, **fields):
    response = MagicMock(status_code=status)
    response.__enter__.return_value = response
    response.json.return_value = {"code": status, "data": data, **fields}
    return response


def test_task_lifecycle_uses_only_the_video_output_and_keeps_download_unauthenticated(monkeypatch, tmp_path):
    settings = provider.video_settings({"hiapi_video_api_key": "video-key"})
    task_id = "tk-hiapi-test"
    url = "https://cdn.hiapi.ai/test.mp4"
    request = Mock(side_effect=[
        _response(200, {"taskId": task_id}),
        _response(429),
        _response(200, {"status": "archiving"}),
        _response(200, {"status": "success", "output": [
            {"type": "first_frame", "url": "https://cdn.hiapi.ai/frame.png"},
            {"type": "video", "url": url},
        ]}),
    ])
    monkeypatch.setattr(provider, "_request", request)
    monkeypatch.setattr(provider.time, "sleep", lambda _: None)
    path = tmp_path / "result.mp4"
    download = Mock(return_value=(path, 4.04, 496, 864))
    monkeypatch.setattr(provider, "download_content", download)

    result = provider.generate_video(
        search_term="a paper boat", video_aspect="9:16", output_dir=tmp_path, settings=settings,
    )

    submit, *polls = request.call_args_list
    assert submit.args == ("POST", provider.TASKS_URL)
    assert submit.kwargs["json"] == {
        "model": provider.DEFAULT_MODEL,
        "input": {
            "prompt": "a paper boat", "duration": 4, "resolution": "480p",
            "aspect_ratio": "9:16", "generate_audio": False,
        },
    }
    assert [poll.args for poll in polls] == [("GET", f"{provider.TASKS_URL}/{task_id}")] * 3
    assert all(
        request_call.kwargs["headers"] == {"Authorization": "Bearer video-key"}
        for request_call in (submit, *polls)
    )
    assert download.call_args == call(
        provider._download_request, provider="hiapi", task_id=task_id, url=url,
        headers={}, output_dir=tmp_path,
    )
    assert result.url == str(path)
    assert result.duration == 4.04
    assert result.source_info["asset_id"] == task_id


def test_unconfirmed_submit_does_not_create_a_second_paid_task(monkeypatch, tmp_path):
    request = Mock(side_effect=requests.Timeout)
    monkeypatch.setattr(provider, "_request", request)
    settings = provider.video_settings({"hiapi_video_api_key": "video-key"})

    with pytest.raises(provider.HiAPIVideoError, match="check the console before retrying"):
        provider.generate_video(
            search_term="a paper boat", video_aspect="9:16",
            output_dir=tmp_path, settings=settings,
        )
    assert request.call_count == 1


@pytest.mark.parametrize(
    "terms, audio_duration, expected_prompts, expected_error",
    [
        (["boat on a quiet pond", "another shot"], 4.1, ["boat on a quiet pond"], None),
        (["boat on a quiet pond", "日落"], 7.0, ["boat on a quiet pond", "Show 日落"], None),
        (["boat on a quiet pond", "x" * 20001], 7.0, [], "prompt"),
    ],
    ids=["fractional-duration", "short-prompt", "invalid-later-prompt"],
)
def test_material_entry_checks_prompts_and_buys_only_needed_clips(
    monkeypatch, tmp_path, terms, audio_duration, expected_prompts, expected_error,
):
    settings = provider.video_settings({"hiapi_video_api_key": "video-key"})
    submitted = []

    def request(method, url, **kwargs):
        if method == "POST":
            submitted.append(kwargs["json"]["input"]["prompt"])
            return _response(200, {"taskId": f"tk-hiapi-test-{len(submitted)}"})
        return _response(200, {
            "status": "success",
            "output": [{"type": "video", "url": "https://cdn.hiapi.ai/test.mp4"}],
        })

    def download(_request, *, task_id, **kwargs):
        return tmp_path / f"{task_id}.mp4", 4.2, 1280, 720

    monkeypatch.setattr(provider, "_request", request)
    monkeypatch.setattr(provider, "download_content", download)
    monkeypatch.setattr(material, "_persist_material_sources", Mock())
    monkeypatch.setattr(material.utils, "task_dir", lambda _: str(tmp_path))
    args = {
        "task_id": "job", "search_terms": terms, "source": "hiapi",
        "audio_duration": audio_duration, "max_clip_duration": 5,
        "hiapi_video_settings": settings,
    }
    if expected_error:
        with pytest.raises(provider.HiAPIVideoError, match=expected_error):
            material.download_videos(**args)
    else:
        assert len(material.download_videos(**args)) == len(expected_prompts)
    assert submitted == expected_prompts


def test_ltx_rejects_square_before_request(monkeypatch, tmp_path):
    request = Mock()
    monkeypatch.setattr(provider, "_request", request)
    settings = provider.video_settings({
        "hiapi_video_api_key": "video-key", "hiapi_video_model": "ltx-2.5-fast/text-to-video",
    })
    with pytest.raises(provider.HiAPIVideoError, match="supports only 16:9 and 9:16"):
        provider.generate_video(
            search_term="a paper boat", video_aspect="1:1",
            output_dir=tmp_path, settings=settings,
        )
    request.assert_not_called()


def test_pipeline_uses_exact_narration_duration_for_hiapi_materials(monkeypatch, tmp_path):
    settings = provider.video_settings({"hiapi_video_api_key": "video-key"})
    params = VideoParams(
        video_subject="A paper boat", video_source="hiapi",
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

    task.start("hiapi-narration-duration", params, stop_at="materials", hiapi_video_settings=settings)

    assert get_materials.call_args.args[3] == pytest.approx(4.1)


def test_cli_requires_charge_confirmation():
    argv = ["--video-subject", "test", "--video-source", "hiapi"]
    with pytest.raises(SystemExit):
        cli.parse_args(argv)
    assert cli.parse_args([*argv, "--confirm-hiapi-charge"]).confirm_hiapi_charge
