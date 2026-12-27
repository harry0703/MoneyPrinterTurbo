from unittest.mock import MagicMock, Mock, call

import pytest
import requests

import cli
from app.models.schema import VideoParams
from app.services import material, task
from app.services import imagineart_video as provider

SUBMIT_URL = f"{provider.BASE_URL}/video/generate"
STATUS_URL = f"{provider.BASE_URL}/generations/gen-1/status"


def _response(status_code, **body):
    response = MagicMock(status_code=status_code, headers={})
    response.__enter__.return_value = response
    response.json.return_value = body
    return response


def _completed(url="https://cdn.imagine.art/gen-1.mp4?signature=x"):
    return _response(
        200, status="success",
        data={"id": "gen-1", "status": "completed", "videos": [{"url": url}]},
    )


@pytest.fixture
def settings(monkeypatch):
    monkeypatch.setattr(provider.time, "sleep", lambda _: None)
    return provider.video_settings({"imagineart_api_key": "imagine-key"})


def test_generation_lifecycle_keeps_the_key_off_the_signed_download(monkeypatch, tmp_path, settings):
    url = "https://cdn.imagine.art/gen-1.mp4?signature=x"
    request = Mock(side_effect=[
        _response(202, status="success", data={"id": "gen-1", "status": "pending"}),
        _response(429, status="error", code=1000, message="slow down"),
        _response(200, status="success", data={"id": "gen-1", "status": "processing"}),
        _completed(url),
    ])
    monkeypatch.setattr(provider, "_request", request)
    path = tmp_path / "result.mp4"
    download = Mock(return_value=(path, 5.04, 480, 864))
    monkeypatch.setattr(provider, "download_content", download)

    result = provider.generate_video(
        search_term="a paper boat", video_aspect="9:16", output_dir=tmp_path, settings=settings,
    )

    submit, *polls = request.call_args_list
    assert submit.args == ("POST", SUBMIT_URL)
    assert submit.kwargs["json"] == {
        "model": provider.DEFAULT_MODEL,
        "input": {
            "prompt": "a paper boat", "aspect_ratio": "9:16",
            "duration": 5, "resolution": "480P",
        },
    }
    assert submit.kwargs["headers"] == {"Authorization": "Bearer imagine-key"}
    assert [poll.args for poll in polls] == [("GET", STATUS_URL)] * 3
    assert all(
        poll.kwargs["headers"] == {"Authorization": "Bearer imagine-key"} for poll in polls
    )
    assert download.call_args == call(
        provider._download_request, provider="imagineart", task_id="gen-1", url=url,
        headers={}, output_dir=tmp_path,
    )
    assert result.url == str(path)
    assert result.source_info["asset_id"] == "gen-1"


@pytest.mark.parametrize("failure", [requests.Timeout(), _response(408), _response(503)])
def test_unconfirmed_submission_is_never_resent(monkeypatch, tmp_path, settings, failure):
    # ImagineArt has no idempotency key, so an ambiguous submission may
    # already be a paid generation and must not be submitted again.
    request = Mock(side_effect=[failure])
    monkeypatch.setattr(provider, "_request", request)

    with pytest.raises(provider.ImagineArtVideoError, match="generation history before retrying"):
        provider.generate_video(
            search_term="a paper boat", video_aspect="9:16", output_dir=tmp_path,
            settings=settings,
        )
    assert request.call_count == 1


def test_rejected_submission_is_not_retried_and_hides_the_key(monkeypatch, tmp_path, settings):
    request = Mock(return_value=_response(
        402, status="error", code=1210, message="credit limit reached for imagine-key",
    ))
    monkeypatch.setattr(provider, "_request", request)

    with pytest.raises(provider.ImagineArtVideoError, match="1210") as caught:
        provider.generate_video(
            search_term="a paper boat", video_aspect="1:1", output_dir=tmp_path,
            settings=settings,
        )
    assert "imagine-key" not in str(caught.value)
    assert request.call_count == 1


def test_failed_generation_keeps_the_generation_id(monkeypatch, tmp_path, settings):
    request = Mock(side_effect=[
        _response(202, status="success", data={"id": "gen-1", "status": "pending"}),
        _response(200, status="success", data={"id": "gen-1", "status": "failed"}),
    ])
    monkeypatch.setattr(provider, "_request", request)

    with pytest.raises(provider.ImagineArtVideoError, match="generation failed") as caught:
        provider.generate_video(
            search_term="a paper boat", video_aspect="16:9", output_dir=tmp_path,
            settings=settings,
        )
    assert caught.value.task_id == "gen-1"


def test_each_model_only_receives_its_catalog_fields():
    kling = provider.build_payload("kling-2.6-pro", "a kite", provider.VideoAspect.square)
    assert kling["input"] == {
        "prompt": "a kite", "aspect_ratio": "1:1", "duration": "5", "generate_audio": False,
    }
    seedance = provider.build_payload(
        "seedance-2.0-fast", "a kite", provider.VideoAspect.square
    )
    assert "generate_audio" not in seedance["input"]


@pytest.mark.parametrize(
    "url", ["http://cdn.imagine.art/a.mp4", "https://user:pass@cdn.imagine.art/a.mp4"]
)
def test_download_refuses_unsafe_result_urls(url):
    with pytest.raises(ValueError, match="invalid video URL"):
        provider._download_request("GET", url)


def test_material_entry_buys_only_the_clips_it_needs(monkeypatch, tmp_path, settings):
    monkeypatch.setattr(provider, "video_settings", lambda: settings)
    submitted = []

    def request(method, url, **kwargs):
        if method == "POST":
            submitted.append(kwargs["json"]["input"]["prompt"])
            return _response(
                202, status="success",
                data={"id": f"gen-{len(submitted)}", "status": "pending"},
            )
        return _completed()

    def download(_request, *, task_id, **kwargs):
        return tmp_path / f"{task_id}.mp4", 5.0, 480, 864

    monkeypatch.setattr(provider, "_request", request)
    monkeypatch.setattr(provider, "download_content", download)
    monkeypatch.setattr(material, "_persist_material_sources", Mock())
    monkeypatch.setattr(material.utils, "task_dir", lambda _: str(tmp_path))

    paths = material.download_videos(
        task_id="job", search_terms=["paper boat", "quiet pond", "unused"],
        source="imagineart", audio_duration=7.0, max_clip_duration=5,
    )
    assert len(paths) == 2
    assert submitted == ["paper boat", "quiet pond"]


def test_invalid_later_prompt_fails_before_any_paid_job(monkeypatch, tmp_path, settings):
    monkeypatch.setattr(provider, "video_settings", lambda: settings)
    request = Mock()
    monkeypatch.setattr(provider, "_request", request)
    monkeypatch.setattr(material.utils, "task_dir", lambda _: str(tmp_path))

    with pytest.raises(provider.ImagineArtVideoError, match="prompt"):
        material.download_videos(
            task_id="job", search_terms=["paper boat", "x" * 2001], source="imagineart",
            audio_duration=7.0, max_clip_duration=5,
        )
    request.assert_not_called()


def test_pipeline_buys_materials_for_the_measured_narration(monkeypatch, tmp_path, settings):
    monkeypatch.setattr(provider, "video_settings", lambda: settings)
    params = VideoParams(
        video_subject="A paper boat", video_source="imagineart",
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

    task.start("imagineart-narration-duration", params, stop_at="materials")

    assert get_materials.call_args.args[3] == pytest.approx(4.1)


def test_cli_requires_charge_confirmation():
    argv = ["--video-subject", "test", "--video-source", "imagineart"]
    with pytest.raises(SystemExit):
        cli.parse_args(argv)
    assert cli.parse_args([*argv, "--confirm-imagineart-charge"]).confirm_imagineart_charge
