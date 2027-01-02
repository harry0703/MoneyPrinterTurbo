"""Background music through useapi.net (all requests mocked)."""

import os
import re
from types import SimpleNamespace
from unittest.mock import patch
from urllib.parse import quote

import pytest
import requests

from app.config import config
from app.models.schema import VideoParams
from app.services import bgm as bgm_service
from app.services import task as task_service
from app.services import useapi_audio, useapi_music


TOKEN = "user:1234-useapi-test-token"
JOB_ID = "job:aaaa-user:1234-user@email.com-bot:flowmusic"
CLIP_ID = "user:1234-user@email.com-clip:a1b2"


def _response(payload=None, status_code=200, headers=None, chunks=None):
    return SimpleNamespace(
        status_code=status_code,
        headers=headers or {},
        json=lambda: payload,
        iter_content=lambda chunk_size: iter(chunks or []),
        close=lambda: None,
    )


def _completed(clips=None):
    return {
        "jobid": JOB_ID,
        "status": "completed",
        "clips": clips
        if clips is not None
        else [
            {
                "clip": CLIP_ID,
                "duration_s": 173.0,
                "audio_url": "https://storage.googleapis.com/x/a1b2.m4a",
            }
        ],
    }


@pytest.fixture(autouse=True)
def restore_config():
    original_app = dict(config.app)
    original_proxy = dict(config.proxy)
    config.app.update(
        {
            "useapi_api_token": TOKEN,
            "useapi_music_model": "flowmusic:lyria-3.5",
            "useapi_poll_interval": 10,
            "useapi_run_timeout": 1800,
        }
    )
    config.proxy.clear()
    with patch.object(useapi_audio.time, "sleep"):
        yield
    config.app.clear()
    config.app.update(original_app)
    config.proxy.clear()
    config.proxy.update(original_proxy)


@pytest.fixture
def fit():
    """Mock FFmpeg: the fitted file is a copy of the downloaded track."""
    calls = []

    def run(command, **kwargs):
        calls.append(command)
        source = command[command.index("-i") + 1]
        with open(source, "rb") as src, open(command[-1], "wb") as dst:
            dst.write(src.read())
        return SimpleNamespace(returncode=0, stderr="", stdout="")

    with (
        patch.object(useapi_music.subprocess, "run", side_effect=run),
        patch.object(bgm_service, "validate_audio_file") as validate,
    ):
        yield SimpleNamespace(calls=calls, validate=validate)


def test_generate_bgm_submits_polls_downloads_and_fits_the_track(tmp_path, fit):
    output = tmp_path / "useapi-bgm-1.mp3"
    submit = _response(
        {"jobid": JOB_ID, "status": "pending", "request": {"mode": "async"}}, 201
    )
    gets = [
        _response({"jobid": JOB_ID, "status": "pending"}),
        _response(_completed()),
        _response(chunks=[b"ID3", b"track"]),
    ]
    with (
        patch.object(useapi_audio.requests, "post", return_value=submit) as post,
        patch.object(useapi_audio.requests, "get", side_effect=gets) as get,
    ):
        result = useapi_music.generate_bgm(
            str(tmp_path / "combined.mp4"), str(output), 42.5, "calm piano"
        )

    assert result == str(output)
    assert output.read_bytes() == b"ID3track"
    assert post.call_args.args[0] == "https://api.useapi.net/v1/flowmusic/music"
    assert post.call_args.kwargs["json"] == {
        "prompt": "calm piano",
        "instrumental": True,
        "model": "lyria-3.5",
        "mode": "async",
    }
    assert post.call_args.kwargs["headers"]["User-Agent"] == "MoneyPrinterTurbo-useapi/1.0"
    urls = [call.args[0] for call in get.call_args_list]
    assert urls[0] == (
        "https://api.useapi.net/v1/flowmusic/jobs/"
        "job%3Aaaaa-user%3A1234-user%40email.com-bot%3Aflowmusic"
    )
    assert urls[2] == (
        "https://api.useapi.net/v1/flowmusic/music/download"
        "?id=user%3A1234-user%40email.com-clip%3Aa1b2&format=mp3"
    )
    assert get.call_args_list[2].kwargs["headers"]["Authorization"] == f"Bearer {TOKEN}"
    # The track is looped or trimmed to the video length.
    command, loop = fit.calls
    assert "-stream_loop" not in command
    assert loop[loop.index("-stream_loop") + 1] == "-1"
    assert loop[loop.index("-i") + 1] == command[-1]
    assert loop[loop.index("-format_whitelist") + 1] == "wav"
    assert loop[loop.index("-t") + 1] == "42.500"
    assert command[command.index("-t") + 1] == "42.500"
    # FFmpeg reads only local audio containers, never a playlist's targets.
    input_index = command.index("-i")
    assert command[command.index("-protocol_whitelist") + 1] == "file,pipe"
    assert command[command.index("-format_whitelist") + 1] == (
        "mp3,mov,aac,wav,flac,ogg,asf"
    )
    assert command.index("-protocol_whitelist") < input_index
    assert command.index("-format_whitelist") < input_index
    # The download is validated before FFmpeg fits it, the result after.
    validated = [call.args[0] for call in fit.validate.call_args_list]
    assert len(validated) == 2
    assert os.path.basename(validated[0]).startswith(".useapi-music-track-")
    assert os.path.basename(validated[1]).startswith(".useapi-music-fitted-")
    assert not [p for p in tmp_path.iterdir() if p.name.startswith(".useapi-music-")]


def test_a_downloaded_file_that_is_not_audio_never_reaches_ffmpeg(tmp_path, fit):
    playlist = b"#EXTM3U\n#EXTINF:10,\nfile:///etc/passwd\n"
    fit.validate.side_effect = bgm_service.BgmUploadError(
        "uploaded file must contain a decodable audio stream"
    )
    with (
        patch.object(
            useapi_audio.requests, "post", return_value=_response(_completed())
        ),
        patch.object(
            useapi_audio.requests, "get", return_value=_response(chunks=[playlist])
        ),
    ):
        with pytest.raises(useapi_music.UseAPIMusicError, match="not audio"):
            useapi_music.generate_bgm("v.mp4", str(tmp_path / "o.mp3"), 10, "x")
    assert fit.calls == []
    fit.validate.assert_called_once()
    assert not (tmp_path / "o.mp3").exists()
    assert not [p for p in tmp_path.iterdir() if p.name.startswith(".useapi-music-")]


def test_job_ids_and_errors_never_expose_the_account_email(tmp_path, fit):
    messages = []
    sink = useapi_music.logger.add(messages.append, level="DEBUG")
    failed = {
        "jobid": JOB_ID,
        "status": "failed",
        "error": {"code": "x", "message": "account user@email.com declined"},
    }
    try:
        with (
            patch.object(
                useapi_audio.requests,
                "post",
                return_value=_response({"jobid": JOB_ID, "status": "pending"}, 201),
            ),
            patch.object(useapi_audio.requests, "get", return_value=_response(failed)),
        ):
            with pytest.raises(useapi_music.UseAPIMusicError) as caught:
                useapi_music.generate_bgm("v.mp4", str(tmp_path / "o.mp3"), 10, "x")
    finally:
        useapi_music.logger.remove(sink)
    text = str(caught.value) + "".join(str(message) for message in messages)
    assert "user@email.com" not in text
    assert "job:aaaa-user:***-bot:flowmusic" in str(caught.value)
    assert "job:aaaa-user:***-bot:flowmusic" in text


def test_a_sync_completed_answer_skips_polling(tmp_path, fit):
    with (
        patch.object(
            useapi_audio.requests, "post", return_value=_response(_completed())
        ),
        patch.object(
            useapi_audio.requests, "get", return_value=_response(chunks=[b"mp3"])
        ) as get,
    ):
        useapi_music.generate_bgm("v.mp4", str(tmp_path / "o.mp3"), 10, "x")
    assert get.call_count == 1
    assert "/flowmusic/music/download" in get.call_args.args[0]


def test_the_track_link_is_used_when_the_mp3_download_fails(tmp_path, fit):
    failures = [_response(status_code=500)] * useapi_audio.DOWNLOAD_ATTEMPTS
    with (
        patch.object(
            useapi_audio.requests, "post", return_value=_response(_completed())
        ),
        patch.object(
            useapi_audio.requests,
            "get",
            side_effect=[*failures, _response(chunks=[b"m4a"])],
        ) as get,
    ):
        useapi_music.generate_bgm("v.mp4", str(tmp_path / "o.mp3"), 10, "x")
    fallback = get.call_args_list[-1]
    assert fallback.args[0] == "https://storage.googleapis.com/x/a1b2.m4a"
    assert "Authorization" not in fallback.kwargs["headers"]


def test_a_failed_job_raises_the_provider_error(tmp_path, fit):
    failed = {
        "jobid": JOB_ID,
        "status": "failed",
        "error": {"code": "moderation_reject", "message": "declined"},
    }
    with (
        patch.object(
            useapi_audio.requests,
            "post",
            return_value=_response({"jobid": JOB_ID, "status": "pending"}, 201),
        ),
        patch.object(useapi_audio.requests, "get", return_value=_response(failed)),
    ):
        with pytest.raises(useapi_music.UseAPIMusicError, match="job failed"):
            useapi_music.generate_bgm("v.mp4", str(tmp_path / "o.mp3"), 10, "x")
    assert not (tmp_path / "o.mp3").exists()
    assert fit.calls == []


@pytest.mark.parametrize(
    "status_code, payload",
    [
        (402, {"error": "User has insufficient credits", "code": 402}),
        (422, {"status": "failed", "error": {"message": "declined"}}),
    ],
)
def test_rejections_are_provider_errors_and_not_retried(tmp_path, status_code, payload):
    with patch.object(
        useapi_audio.requests, "post", return_value=_response(payload, status_code)
    ) as post:
        with pytest.raises(useapi_music.UseAPIMusicError, match=f"HTTP {status_code}"):
            useapi_music.generate_bgm("v.mp4", str(tmp_path / "o.mp3"), 10, "x")
    post.assert_called_once()


def test_busy_accounts_wait_then_submit_again(tmp_path, fit):
    busy = _response({"error": "All 3 FlowMusic accounts are at maxJobs"}, 429)
    with (
        patch.object(
            useapi_audio.requests, "post", side_effect=[busy, _response(_completed())]
        ) as post,
        patch.object(useapi_audio.requests, "get", return_value=_response(chunks=[b"a"])),
    ):
        useapi_music.generate_bgm("v.mp4", str(tmp_path / "o.mp3"), 10, "x")
    assert post.call_count == 2


def test_an_ambiguous_submission_is_not_retried(tmp_path):
    import requests

    with patch.object(
        useapi_audio.requests,
        "post",
        side_effect=requests.exceptions.ReadTimeout("timed out"),
    ) as post:
        with pytest.raises(useapi_music.UseAPIMusicError, match="no response"):
            useapi_music.generate_bgm("v.mp4", str(tmp_path / "o.mp3"), 10, "x")
    post.assert_called_once()


def test_invalid_inputs_fail_before_any_request(tmp_path):
    with patch.object(useapi_audio.requests, "post") as post:
        for duration in (0, -1, float("nan"), "bad", 4000):
            with pytest.raises(useapi_music.UseAPIMusicError):
                useapi_music.generate_bgm("v.mp4", str(tmp_path / "o.mp3"), duration)
        with pytest.raises(useapi_music.UseAPIMusicError, match="2000"):
            useapi_music.generate_bgm("v.mp4", str(tmp_path / "o.mp3"), 10, "x" * 2001)
        config.app["useapi_api_token"] = ""
        with patch.dict(os.environ, {"USEAPI_TOKEN": ""}, clear=False):
            assert useapi_music.is_enabled() is False
            with pytest.raises(useapi_music.UseAPIMusicError, match="token"):
                useapi_music.generate_bgm("v.mp4", str(tmp_path / "o.mp3"), 10)
    post.assert_not_called()


def test_model_choice_names_the_service_and_rejects_unknown_values(tmp_path):
    config.app["useapi_music_model"] = "flowmusic:lyria-3-pro"
    assert useapi_music.model_choice() == "flowmusic:lyria-3-pro"
    for unset in ("", None):
        config.app["useapi_music_model"] = unset
        assert useapi_music.model_choice() == useapi_music.DEFAULT_MODEL
    # Falling back would spend credits on a service the user did not choose.
    with (
        patch.object(useapi_audio.requests, "get") as get,
        patch.object(useapi_audio.requests, "post") as post,
    ):
        for unknown in ("flowmusic:lyria-9", "lyria-3.5", "other:lyria-3.5"):
            config.app["useapi_music_model"] = unknown
            with pytest.raises(useapi_music.UseAPIMusicAccessError, match="useapi_music_model"):
                useapi_music.validate_generation_access()
            with pytest.raises(useapi_music.UseAPIMusicError, match="useapi_music_model"):
                useapi_music.generate_bgm("v.mp4", str(tmp_path / "o.mp3"), 10, "x")
    get.assert_not_called()
    post.assert_not_called()


def test_the_selected_model_is_submitted(tmp_path, fit):
    config.app["useapi_music_model"] = "flowmusic:lyria-3-pro"
    with (
        patch.object(
            useapi_audio.requests, "post", return_value=_response(_completed())
        ) as post,
        patch.object(useapi_audio.requests, "get", return_value=_response(chunks=[b"a"])),
    ):
        useapi_music.generate_bgm("v.mp4", str(tmp_path / "o.mp3"), 10, "x")
    assert post.call_args.kwargs["json"]["model"] == "lyria-3-pro"


def test_every_model_choice_resolves_to_its_service():
    assert useapi_music.DEFAULT_MODEL in useapi_music.MODELS
    assert tuple(useapi_music.MODELS) == (
        "flowmusic:lyria-3.5",
        "flowmusic:lyria-3-pro",
        "acemusic:acemusic-v1",
        "acemusic:acemusic-v1.1",
        "acemusic:ace-step-1.5-xl",
        "mureka:V9.5",
        "mureka:V9",
        "mureka:V8",
        "mureka:O2",
        "mureka:V7.6",
        "mureka:V7.5-all",
        "minimax:music-3.0",
        "minimax:music-2.6",
        "tempolor:i4",
    )
    assert tuple(useapi_music.MODELS.values()) == (
        "Google Flow Music: Lyria 3.5",
        "Google Flow Music: Lyria 3 Pro",
        "ACE Music: v1",
        "ACE Music: v1.1 Preview",
        "ACE Music: ACE-Step v1.5 XL",
        "Mureka: V9.5",
        "Mureka: V9",
        "Mureka: V8",
        "Mureka: O2",
        "Mureka: V7.6",
        "Mureka: V7.5-all",
        "MiniMax: Music 3.0",
        "MiniMax: Music 2.6",
        "TemPolor: i4",
    )
    for choice, label in useapi_music.MODELS.items():
        service_id, _, model = choice.partition(":")
        service = useapi_music.SERVICES[service_id]
        assert model in service.models
        assert label == f"{service.label}: {service.models[model]}"
        assert service.submit_url.startswith("https://api.useapi.net/v1/")


def test_a_failure_after_acceptance_keeps_the_masked_job_id(tmp_path, fit):
    masked = "job:aaaa-user:***-bot:flowmusic"
    gets = {
        "polling": _response({"error": "gone"}, 404),
        "no track": _response(_completed(clips=[])),
    }
    for answer in gets.values():
        with (
            patch.object(
                useapi_audio.requests,
                "post",
                return_value=_response({"jobid": JOB_ID, "status": "pending"}, 201),
            ) as post,
            patch.object(useapi_audio.requests, "get", return_value=answer),
        ):
            with pytest.raises(useapi_music.UseAPIMusicError) as caught:
                useapi_music.generate_bgm("v.mp4", str(tmp_path / "o.mp3"), 10, "x")
        assert caught.value.job_id == masked
        post.assert_called_once()


def test_a_failed_generation_keeps_the_previous_output(tmp_path, fit):
    output = tmp_path / "o.mp3"
    output.write_bytes(b"previous")
    fit.validate.side_effect = [None, bgm_service.BgmUploadError("broken")]
    with (
        patch.object(
            useapi_audio.requests, "post", return_value=_response(_completed())
        ),
        patch.object(useapi_audio.requests, "get", return_value=_response(chunks=[b"a"])),
    ):
        with pytest.raises(useapi_music.UseAPIMusicError, match="cannot decode"):
            useapi_music.generate_bgm("v.mp4", str(output), 10, "x")
    assert output.read_bytes() == b"previous"
    assert [p.name for p in tmp_path.iterdir()] == ["o.mp3"]


def test_default_prompt_is_instrumental_and_names_the_subject():
    prompt = useapi_music.default_prompt("a paper boat at dawn")
    assert "Instrumental" in prompt and "no vocals" in prompt
    assert prompt.endswith("Topic: a paper boat at dawn")
    assert "Topic:" in useapi_music.default_prompt("", "A script about foxes.")
    assert "Topic:" not in useapi_music.default_prompt()
    long_prompt = useapi_music.default_prompt("word " * 500)
    assert len(long_prompt) <= useapi_music.MAX_PROMPT_LENGTH


def test_task_uses_the_subject_prompt_only_when_the_style_is_empty():
    params = VideoParams(video_subject="a paper boat", bgm_type="useapi")
    assert task_service._get_video_music_prompt(params).endswith("Topic: a paper boat")
    params.video_music_prompt = "lo-fi piano"
    assert task_service._get_video_music_prompt(params) == "lo-fi piano"
    params = VideoParams(video_subject="a paper boat", bgm_type="elevenlabs")
    assert task_service._get_video_music_prompt(params) == ""


def test_useapi_is_registered_as_a_video_music_provider():
    provider = task_service._VIDEO_MUSIC_PROVIDERS["useapi"]
    assert provider["service"] is useapi_music
    assert provider["error_type"] is useapi_music.UseAPIMusicError
    assert provider["suffix"] == ".mp3"
    assert provider["warning_code"] == "useapi_bgm_failed"
    for name in ("is_enabled", "generate_bgm", "validate_generation_access"):
        assert callable(getattr(useapi_music, name))


def test_connection_check_counts_working_accounts_without_generating():
    accounts = {
        "a@example.com": {"email": "a@example.com", "tier": "plus"},
        "b@example.com": {"email": "b@example.com", "error": "refresh token rejected"},
    }
    with (
        patch.object(
            useapi_audio.requests, "get", return_value=_response(accounts)
        ) as get,
        patch.object(useapi_audio.requests, "post") as post,
    ):
        assert useapi_music.test_connection() == 1
    assert get.call_args.args[0] == "https://api.useapi.net/v1/flowmusic/accounts"
    post.assert_not_called()


def test_connection_check_uses_the_settings_it_is_given_not_the_saved_ones():
    _choose("acemusic")
    pending = {"useapi_api_token": "pending-token", "useapi_music_model": "mureka:V9"}
    accounts = {"111": {"account": "111"}, "222": {"account": "222"}}
    with patch.object(
        useapi_audio.requests, "get", return_value=_response(accounts)
    ) as get:
        assert useapi_music.test_connection(pending) == 2
    assert get.call_args.args[0] == "https://api.useapi.net/v1/mureka/accounts"
    assert get.call_args.kwargs["headers"]["Authorization"] == "Bearer pending-token"
    # An unknown pending model is refused, not replaced by the saved one.
    with patch.object(useapi_audio.requests, "get") as get:
        with pytest.raises(useapi_music.UseAPIMusicAccessError, match="Unsupported"):
            useapi_music.test_connection({**pending, "useapi_music_model": "nope:x"})
    get.assert_not_called()


def test_preflight_stops_only_on_certain_failures():
    with patch.object(useapi_audio.requests, "get", return_value=_response({})):
        with pytest.raises(useapi_music.UseAPIMusicAccessError, match="No working"):
            useapi_music.validate_generation_access()
    with patch.object(
        useapi_audio.requests, "get", return_value=_response({"error": "x"}, 401)
    ):
        with pytest.raises(useapi_music.UseAPIMusicAccessError):
            useapi_music.validate_generation_access()
    # An outage proves nothing; generation itself decides.
    with patch.object(
        useapi_audio.requests, "get", return_value=_response({"error": "x"}, 503)
    ):
        useapi_music.validate_generation_access()


# --- ACE Music, Mureka, MiniMax and TemPolor -------------------------------
#
# Each service names its job and status fields differently; the scenarios hold
# what the documented answers look like.  GET answers are mocked in call order:
# [free account read, Mureka only] polls... [download link read, TemPolor only]
# and the audio file.

ACE_ID = "j1114-u12345-email:user@email.com-task:so_a.so_b-bot:acemusic"
ACE_SONG = "user:12345-user@email.com-song:so_a"
MUREKA_ID = "j0121-u777-a111-bot:mureka"
MINIMAX_ID = "user:12345-minimax:678-music:999"
TEMPOLOR_ID = "user:12345-tempolor:678-job:abc"
TEMPOLOR_SECOND_ID = "user:12345-tempolor:678-job:def"
API = "https://api.useapi.net/v1"


def _segment(value):
    return quote(value, safe="")


def _scenarios():
    ace_done = {
        "jobid": ACE_ID,
        "status": "completed",
        "songs": [
            {
                "songId": ACE_SONG,
                "taskId": "so_a",
                "status": "succeeded",
                "audioUrl": "https://acemusic.ai/data/so_a.mp3",
                "playUrl": "https://acemusic.ai/data/play-a.mp3",
            },
            {
                "songId": "user:12345-user@email.com-song:so_b",
                "taskId": "so_b",
                "status": "succeeded",
                "audioUrl": "https://acemusic.ai/data/so_b.mp3",
                "playUrl": "https://acemusic.ai/data/play-b.mp3",
            },
        ],
    }
    mureka_done = {
        "jobid": MUREKA_ID,
        "status": "completed",
        "response": {
            "songs": [
                {"song_id": "user:777-mureka:1-song:1", "mp3_url": "https://cdn.example/a.mp3"},
                {"song_id": "user:777-mureka:1-song:2", "mp3_url": "https://cdn.example/b.mp3"},
            ]
        },
    }
    minimax_done = {
        "musicId": MINIMAX_ID,
        "status": 2,
        "statusLabel": "completed",
        "statusFinal": True,
        "audio_url": "https://cdn.example/minimax.mp3",
    }
    tempolor_done = {"job_id": TEMPOLOR_ID, "status": 30, "status_name": "COMPLETED"}
    return {
        "acemusic": SimpleNamespace(
            models=("acemusic-v1", "acemusic-v1.1", "ace-step-1.5-xl"),
            job_id=ACE_ID,
            submit_url=f"{API}/acemusic/music",
            submit=lambda: _response(
                {"jobid": ACE_ID, "type": "music", "status": "processing"}, 201
            ),
            payload=lambda model, prompt: {
                "mode": "generate",
                "style": prompt,
                "instrumental": True,
                "model": model,
                "async": True,
            },
            pre=lambda: [],
            pending={"jobid": ACE_ID, "status": "processing"},
            done=ace_done,
            failed={
                "jobid": ACE_ID,
                "status": "failed",
                "code": 422,
                "error": "ACE Music could not make the song for user@email.com",
            },
            poll_url=f"{API}/acemusic/jobs/{_segment(ACE_ID)}",
            after=lambda: [],
            file_url="https://acemusic.ai/data/play-a.mp3",
            accounts_url=f"{API}/acemusic/accounts",
            working={"a@example.com": {"email": "a@example.com", "health": "OK"}},
            broken={
                "b@example.com": {
                    "email": "b@example.com",
                    "health": "error",
                    "error": "refused the stored password",
                }
            },
            limits={"acemusic-v1": 1000, "acemusic-v1.1": 1000, "ace-step-1.5-xl": 512},
        ),
        "mureka": SimpleNamespace(
            models=("V9.5", "V9", "V8", "O2", "V7.6", "V7.5-all"),
            job_id=MUREKA_ID,
            submit_url=f"{API}/mureka/music/create-instrumental",
            submit=lambda: _response({"jobid": MUREKA_ID, "status": "created"}, 201),
            payload=lambda model, prompt: {
                "prompt": prompt,
                "model": model,
                "async": True,
                "account": "111",
            },
            pre=lambda: [
                _response({"111": {"account": "111", "email": "owner@email.com"}})
            ],
            pending={"jobid": MUREKA_ID, "status": "created"},
            done=mureka_done,
            failed={
                "jobid": MUREKA_ID,
                "status": "failed",
                "code": 400,
                "error": "Content policy violation for user@email.com",
            },
            poll_url=f"{API}/mureka/jobs/{_segment(MUREKA_ID)}",
            after=lambda: [],
            file_url="https://cdn.example/a.mp3",
            accounts_url=f"{API}/mureka/accounts",
            working={"111": {"account": "111", "email": "owner@email.com"}},
            broken={"222": {"account": "222", "error": "re-link the account"}},
            limits={
                model: 1000 for model in ("V9.5", "V9", "V8", "O2", "V7.6", "V7.5-all")
            },
        ),
        "minimax": SimpleNamespace(
            models=("music-3.0", "music-2.6"),
            job_id=MINIMAX_ID,
            submit_url=f"{API}/minimax/music/create",
            submit=lambda: _response(
                [{"musicId": MINIMAX_ID, "status": 1, "statusLabel": "processing"}], 201
            ),
            payload=lambda model, prompt: {
                "prompt": prompt,
                "instrumental": True,
                "model": model,
                "quantity": 1,
                "stream": False,
            },
            pre=lambda: [],
            pending={"musicId": MINIMAX_ID, "status": 1, "statusLabel": "processing"},
            done=minimax_done,
            failed={"musicId": MINIMAX_ID, "status": 4, "statusLabel": "moderated"},
            poll_url=f"{API}/minimax/music/{_segment(MINIMAX_ID)}",
            after=lambda: [],
            file_url="https://cdn.example/minimax.mp3",
            accounts_url=f"{API}/minimax/accounts",
            working={"123": {"account": "123", "supportMusic": True}},
            broken={"456": {"account": "456", "error": "pending account error"}},
            limits={"music-3.0": 2000, "music-2.6": 2000},
        ),
        "tempolor": SimpleNamespace(
            models=("i4",),
            job_id=TEMPOLOR_ID,
            submit_url=f"{API}/tempolor/music/instrumental",
            submit=lambda: _response(
                {"result": True, "jobs": [TEMPOLOR_ID, TEMPOLOR_SECOND_ID]}
            ),
            payload=lambda model, prompt: {"prompt": prompt, "model_instrumental": model},
            pre=lambda: [],
            pending={"job_id": TEMPOLOR_ID, "status": 5, "status_name": "GENERATING"},
            done=tempolor_done,
            failed={"job_id": TEMPOLOR_ID, "status": 12, "status_name": "FAILED"},
            poll_url=f"{API}/tempolor/music/{_segment(TEMPOLOR_ID)}",
            after=lambda: [
                _response(
                    {"url": "https://ugc-cdn.example/t.mp3?auth_key=k", "remainSeconds": 0}
                )
            ],
            file_url="https://ugc-cdn.example/t.mp3?auth_key=k",
            accounts_url=f"{API}/tempolor/accounts",
            working={"u1": {"user_id": "u1", "maxJobs": 10}},
            broken={"u2": {"user_id": "u2", "benchedUntil": "2999-01-01T00:00:00.000Z"}},
            limits={"i4": 2000},
        ),
    }


SCENARIOS = _scenarios()
SERVICE_IDS = tuple(SCENARIOS)
MODEL_CHOICES = [
    f"{service_id}:{model}"
    for service_id, scenario in SCENARIOS.items()
    for model in scenario.models
]


def _choose(service_id, model=None):
    config.app["useapi_music_model"] = f"{service_id}:{model or SCENARIOS[service_id].models[0]}"


def _gets(service_id, *polls, file_chunks=(b"ID3", b"track")):
    """The GET answers in call order for one generation."""
    scenario = SCENARIOS[service_id]
    return [
        *scenario.pre(),
        *(_response(poll) for poll in polls),
        *scenario.after(),
        _response(chunks=list(file_chunks)),
    ]


def _run(service_id, tmp_path, *, post=None, gets=None, prompt="calm piano", model=None):
    """One generation on mocked requests; the music error is returned, not raised."""
    scenario = SCENARIOS[service_id]
    _choose(service_id, model)
    post = post if post is not None else [scenario.submit()]
    if gets is None:
        gets = _gets(service_id, scenario.pending, scenario.done)
    error = None
    with (
        patch.object(useapi_audio.requests, "post", side_effect=post) as post_mock,
        patch.object(useapi_audio.requests, "get", side_effect=gets) as get_mock,
    ):
        try:
            useapi_music.generate_bgm("v.mp4", str(tmp_path / "o.mp3"), 10, prompt)
        except useapi_music.UseAPIMusicError as exc:
            error = exc
    return SimpleNamespace(post=post_mock, get=get_mock, error=error)


def _generate(service_id, tmp_path, **kwargs):
    run = _run(service_id, tmp_path, **kwargs)
    assert run.error is None, run.error
    return run.post, run.get


def _fails(service_id, tmp_path, match=None, **kwargs):
    run = _run(service_id, tmp_path, **kwargs)
    assert run.error is not None, "the generation was expected to fail"
    if match:
        assert re.search(match, str(run.error)), str(run.error)
    return run


@pytest.mark.parametrize("service_id", SERVICE_IDS)
def test_each_service_submits_polls_downloads_and_fits_the_first_track(
    service_id, tmp_path, fit
):
    scenario = SCENARIOS[service_id]
    post, get = _generate(service_id, tmp_path, prompt="calm piano")

    assert (tmp_path / "o.mp3").read_bytes() == b"ID3track"
    assert post.call_count == 1
    assert post.call_args.args[0] == scenario.submit_url
    assert post.call_args.kwargs["json"] == scenario.payload(scenario.models[0], "calm piano")
    assert post.call_args.kwargs["headers"]["Authorization"] == f"Bearer {TOKEN}"
    urls = [call.args[0] for call in get.call_args_list]
    # Only the one job id of the submission answer is polled.
    assert urls.count(scenario.poll_url) == 2
    assert urls[-1] == scenario.file_url
    # The token goes only to api.useapi.net, never to a vendor's file link.
    for call in get.call_args_list:
        sent = "Authorization" in call.kwargs["headers"]
        assert sent == call.args[0].startswith(API + "/"), call.args[0]
    assert len(fit.calls) == 2
    assert len(fit.validate.call_args_list) == 2


@pytest.mark.parametrize("choice", MODEL_CHOICES)
def test_every_model_is_submitted_with_its_id(choice, tmp_path, fit):
    service_id, _, model = choice.partition(":")
    post, _get = _generate(service_id, tmp_path, model=model, prompt="x")
    body = post.call_args.kwargs["json"]
    assert body == SCENARIOS[service_id].payload(model, "x")
    # An instrumental is always asked for, and never together with lyrics.
    assert "lyrics" not in body
    assert body.get("instrumental", True) is True


def test_services_that_make_two_tracks_use_the_first(tmp_path, fit):
    _post, get = _generate("acemusic", tmp_path)
    assert get.call_args_list[-1].args[0] == "https://acemusic.ai/data/play-a.mp3"
    _post, get = _generate("mureka", tmp_path)
    assert get.call_args_list[-1].args[0] == "https://cdn.example/a.mp3"
    # TemPolor answers with two job ids: only the first is read.
    _post, get = _generate("tempolor", tmp_path)
    assert all(_segment(TEMPOLOR_SECOND_ID) not in c.args[0] for c in get.call_args_list)


def test_mureka_names_its_first_working_account(tmp_path, fit):
    accounts = _response(
        {
            "999": {"account": "999", "error": "re-link the account"},
            "111": {"account": "111"},
            "222": {"account": "222"},
        }
    )
    gets = [accounts, *_gets("mureka", SCENARIOS["mureka"].done)[1:]]
    post, get = _generate("mureka", tmp_path, gets=gets)
    assert post.call_args.kwargs["json"]["account"] == "111"
    assert get.call_args_list[0].args[0] == f"{API}/mureka/accounts"


def test_mureka_without_a_working_account_stops_before_the_paid_request(tmp_path):
    for accounts in (_response({}), _response({"error": "none"}, 404)):
        _choose("mureka")
        with (
            patch.object(useapi_audio.requests, "post") as post,
            patch.object(useapi_audio.requests, "get", return_value=accounts),
        ):
            with pytest.raises(useapi_music.UseAPIMusicAccessError, match="No working Mureka"):
                useapi_music.generate_bgm("v.mp4", str(tmp_path / "o.mp3"), 10, "x")
        post.assert_not_called()


@pytest.mark.parametrize("service_id", SERVICE_IDS)
def test_a_failed_job_keeps_its_id_and_downloads_nothing(service_id, tmp_path, fit):
    scenario = SCENARIOS[service_id]
    gets = [*scenario.pre(), _response(scenario.failed)]
    run = _fails(service_id, tmp_path, match="job failed", gets=gets)
    masked = useapi_audio.safe_job_id(scenario.job_id)
    assert run.error.job_id == masked
    assert masked in str(run.error)
    assert len(run.get.call_args_list) == len(gets)
    assert fit.calls == []
    assert not (tmp_path / "o.mp3").exists()


@pytest.mark.parametrize(
    "service_id, status",
    [("minimax", 3), ("minimax", 4), ("tempolor", 10), ("tempolor", 12), ("tempolor", 29)],
)
def test_the_services_own_failure_statuses_end_the_wait(service_id, status, tmp_path, fit):
    scenario = SCENARIOS[service_id]
    failed = {**scenario.failed, "status": status}
    gets = [*scenario.pre(), _response(scenario.pending), _response(failed)]
    _fails(service_id, tmp_path, match="job failed", gets=gets)
    assert fit.calls == []


@pytest.mark.parametrize("status", [0, 1])
def test_minimax_waits_while_pending_or_processing(status, tmp_path, fit):
    scenario = SCENARIOS["minimax"]
    pending = {**scenario.pending, "status": status}
    gets = _gets("minimax", pending, pending, scenario.done)
    _post, get = _generate("minimax", tmp_path, gets=gets)
    assert [c.args[0] for c in get.call_args_list].count(scenario.poll_url) == 3


@pytest.mark.parametrize("status", [0, 5, 9])
def test_tempolor_waits_while_generating_and_finishes_at_30_or_more(status, tmp_path, fit):
    scenario = SCENARIOS["tempolor"]
    pending = {**scenario.pending, "status": status}
    gets = _gets("tempolor", pending, {**scenario.done, "status": 31})
    _post, get = _generate("tempolor", tmp_path, gets=gets)
    assert [c.args[0] for c in get.call_args_list].count(scenario.poll_url) == 2


@pytest.mark.parametrize("service_id", SERVICE_IDS)
def test_an_unknown_status_stops_without_a_guess_and_keeps_the_id(service_id, tmp_path, fit):
    scenario = SCENARIOS[service_id]
    strange = {"status": {"minimax": 9, "tempolor": -1}.get(service_id, "???")}
    gets = [*scenario.pre(), _response(strange)]
    run = _fails(service_id, tmp_path, match="unknown job status", gets=gets)
    assert run.error.job_id == useapi_audio.safe_job_id(scenario.job_id)
    assert fit.calls == []


@pytest.mark.parametrize("service_id", SERVICE_IDS)
def test_a_completed_job_without_a_track_keeps_the_id(service_id, tmp_path, fit):
    scenario = SCENARIOS[service_id]
    empty = {
        "acemusic": {
            "jobid": ACE_ID,
            "status": "completed",
            "songs": [{"songId": ACE_SONG, "status": "deleted"}],
        },
        "mureka": {"jobid": MUREKA_ID, "status": "completed", "response": {"songs": []}},
        "minimax": {"musicId": MINIMAX_ID, "status": 2, "audio_url": ""},
        "tempolor": {"job_id": TEMPOLOR_ID, "status": 30},
    }[service_id]
    if service_id == "tempolor":
        # The record is final, but TemPolor then offers no download link.
        gets = [_response(empty), _response({"error": "x"})]
        run = _fails(service_id, tmp_path, match="no download link", gets=gets)
    else:
        gets = [*scenario.pre(), _response(empty)]
        run = _fails(service_id, tmp_path, match="without a track", gets=gets)
    assert run.error.job_id == useapi_audio.safe_job_id(scenario.job_id)


@pytest.mark.parametrize("service_id", SERVICE_IDS)
def test_a_submission_without_a_job_id_is_unconfirmed_and_not_retried(service_id, tmp_path):
    scenario = SCENARIOS[service_id]
    empty = {
        "acemusic": {"status": "processing"},
        "mureka": {"status": "created"},
        "minimax": [],
        "tempolor": {"result": True, "jobs": []},
    }[service_id]
    run = _fails(
        service_id,
        tmp_path,
        match="without a job id",
        post=[_response(empty, 201)],
        gets=scenario.pre(),
    )
    run.post.assert_called_once()


@pytest.mark.parametrize(
    "service_id, status_code, payload",
    [
        ("acemusic", 402, {"error": "The useapi.net subscription is not active", "code": 402}),
        ("acemusic", 403, {"error": "This needs a paid ACE Music plan", "code": 403}),
        ("acemusic", 412, {"error": "Not enough credits", "code": 412, "cost": 4}),
        ("mureka", 400, {"error": "Content policy violation", "code": 400}),
        ("mureka", 596, {"error": "Session refresh failed", "code": "REFRESH_FAILED"}),
        ("minimax", 412, {"error": "Insufficient credits"}),
        ("minimax", 422, {"error": "Prompt rejected by content moderation", "code": 422}),
        ("minimax", 596, {"error": "Your minimax account has pending error"}),
        ("tempolor", 402, {"error": "Subscription required", "code": 402}),
        ("tempolor", 422, {"error": "TemPolor content moderation rejected the prompt"}),
        ("tempolor", 596, {"error": "Account signed out"}),
    ],
)
def test_documented_rejections_are_readable_and_not_retried(
    service_id, status_code, payload, tmp_path
):
    run = _fails(
        service_id,
        tmp_path,
        post=[_response(payload, status_code)],
        gets=SCENARIOS[service_id].pre(),
    )
    run.post.assert_called_once()
    assert f"HTTP {status_code}" in str(run.error)
    assert payload["error"] in str(run.error)


def test_a_rejected_ace_music_job_keeps_the_job_id_of_its_record(tmp_path):
    scenario = SCENARIOS["acemusic"]
    run = _fails("acemusic", tmp_path, post=[_response(scenario.failed, 422)], gets=[])
    run.post.assert_called_once()
    assert run.error.job_id == useapi_audio.safe_job_id(ACE_ID)
    assert "user@email.com" not in str(run.error) + run.error.job_id


@pytest.mark.parametrize("service_id", SERVICE_IDS)
@pytest.mark.parametrize(
    "failure",
    [
        requests.exceptions.ReadTimeout("timed out"),
        requests.exceptions.ConnectionError("reset"),
        _response({"error": "gateway"}, 504),
        _response({"error": "bad gateway"}, 502),
        _response({"error": "unavailable"}, 503),
        _response(None, 301),
    ],
)
def test_an_ambiguous_submission_is_never_sent_twice(service_id, failure, tmp_path):
    run = _fails(
        service_id,
        tmp_path,
        post=[failure],
        gets=SCENARIOS[service_id].pre(),
    )
    run.post.assert_called_once()


def test_tempolor_418_means_the_tracks_exist_and_are_read_not_submitted_again(
    tmp_path, fit
):
    created = _response(
        {"error": "scheduling failed", "code": 418, "jobs": [TEMPOLOR_ID, TEMPOLOR_SECOND_ID]},
        418,
    )
    post, get = _generate("tempolor", tmp_path, post=[created])
    post.assert_called_once()
    assert get.call_args_list[0].args[0] == SCENARIOS["tempolor"].poll_url


@pytest.mark.parametrize("service_id", SERVICE_IDS)
def test_a_busy_answer_waits_the_retry_after_time_then_submits_again(
    service_id, tmp_path, fit
):
    scenario = SCENARIOS[service_id]
    busy = _response({"error": "all accounts are busy"}, 429, headers={"Retry-After": "7"})
    with patch.object(useapi_audio.time, "sleep") as sleep:
        post, _get = _generate(service_id, tmp_path, post=[busy, scenario.submit()])
    assert post.call_count == 2
    assert sleep.call_args_list[0].args == (7.0,)


@pytest.mark.parametrize("service_id", SERVICE_IDS)
def test_accounts_that_stay_busy_stop_after_the_documented_number_of_pauses(
    service_id, tmp_path
):
    busy = _response({"error": "busy"}, 429, headers={"Retry-After": "2"})
    _choose(service_id)
    with (
        patch.object(useapi_audio.requests, "get", side_effect=SCENARIOS[service_id].pre()),
        patch.object(useapi_audio.requests, "post", return_value=busy) as post,
    ):
        with pytest.raises(useapi_music.UseAPIMusicError, match="nothing was started"):
            useapi_music.generate_bgm("v.mp4", str(tmp_path / "o.mp3"), 10, "x")
    assert post.call_count == useapi_audio.MAX_SUBMIT_BUSY_RETRIES + 1


@pytest.mark.parametrize("service_id", SERVICE_IDS)
def test_a_failed_download_keeps_the_job_id_and_the_token_stays_home(
    service_id, tmp_path, fit
):
    scenario = SCENARIOS[service_id]
    failures = [_response(status_code=500)] * useapi_audio.DOWNLOAD_ATTEMPTS
    gets = [*scenario.pre(), _response(scenario.done), *scenario.after(), *failures]
    if service_id == "acemusic":
        # The documented MP3 link read has no answer either.
        gets.append(_response({"error": "gone"}, 404))
    run = _fails(service_id, tmp_path, gets=gets)
    assert run.error.job_id == useapi_audio.safe_job_id(scenario.job_id)
    for call in run.get.call_args_list:
        sent = "Authorization" in call.kwargs["headers"]
        assert sent == call.args[0].startswith(API + "/")
    assert not (tmp_path / "o.mp3").exists()


def test_ace_music_asks_for_a_fresh_mp3_link_when_the_track_link_fails(tmp_path, fit):
    scenario = SCENARIOS["acemusic"]
    failures = [_response(status_code=500)] * useapi_audio.DOWNLOAD_ATTEMPTS
    fresh = _response(
        {
            "songId": ACE_SONG,
            "url": "https://acemusic.ai/data/so_a.mp3",
            "playUrl": "https://acemusic.ai/data/fresh.mp3",
        }
    )
    gets = [
        _response(scenario.pending),
        _response(scenario.done),
        *failures,
        fresh,
        _response(chunks=[b"ID3"]),
    ]
    _post, get = _generate("acemusic", tmp_path, gets=gets)
    link_read = get.call_args_list[-2]
    assert link_read.args[0] == (
        f"{API}/acemusic/music/download?songId={_segment(ACE_SONG)}&format=mp3"
    )
    assert "Authorization" in link_read.kwargs["headers"]
    last = get.call_args_list[-1]
    assert last.args[0] == "https://acemusic.ai/data/fresh.mp3"
    assert "Authorization" not in last.kwargs["headers"]


@pytest.mark.parametrize("choice", MODEL_CHOICES)
def test_prompts_over_the_services_limit_fail_before_any_request(choice, tmp_path):
    service_id, _, model = choice.partition(":")
    limit = SCENARIOS[service_id].limits[model]
    assert useapi_music.prompt_limit_for_model(choice) == limit
    config.app["useapi_music_model"] = choice
    assert useapi_music.prompt_limit() == limit
    with (
        patch.object(useapi_audio.requests, "post") as post,
        patch.object(useapi_audio.requests, "get") as get,
    ):
        with pytest.raises(useapi_music.UseAPIMusicError, match=str(limit)):
            useapi_music.generate_bgm(
                "v.mp4", str(tmp_path / "o.mp3"), 10, "x" * (limit + 1)
            )
    post.assert_not_called()
    get.assert_not_called()


def test_a_prompt_of_exactly_the_limit_is_submitted(tmp_path, fit):
    post, _get = _generate(
        "acemusic", tmp_path, model="ace-step-1.5-xl", prompt="x" * 512
    )
    assert len(post.call_args.kwargs["json"]["style"]) == 512


def test_flow_music_keeps_the_shared_prompt_limit():
    assert useapi_music.prompt_limit_for_model("flowmusic:lyria-3.5") == 2000
    assert useapi_music.prompt_limit_for_model("unknown:model") == 2000
    config.app["useapi_music_model"] = "unknown:model"
    assert useapi_music.prompt_limit() == 2000


@pytest.mark.parametrize("choice", list(useapi_music.MODELS))
def test_the_default_prompt_always_fits_the_selected_service(choice):
    config.app["useapi_music_model"] = choice
    limit = useapi_music.prompt_limit()
    for subject, script in (
        ("", ""),
        ("a paper boat at dawn", ""),
        ("word " * 500, ""),
        ("", "A long script about foxes. " * 100),
    ):
        prompt = useapi_music.default_prompt(subject, script, limit)
        assert 0 < len(prompt) <= limit
        assert "no vocals" in prompt
    params = VideoParams(video_subject="word " * 500, bgm_type="useapi")
    assert len(task_service._get_video_music_prompt(params)) <= limit
    # Even a tiny limit never cuts the instruction itself.
    assert useapi_music.default_prompt("topic", "", 10).startswith("Instrumental")


def test_the_task_preflight_reads_the_limit_of_the_selected_model():
    service = task_service._VIDEO_MUSIC_PROVIDERS["useapi"]["service"]
    config.app["useapi_music_model"] = "acemusic:ace-step-1.5-xl"
    assert service.prompt_limit() == 512
    config.app["useapi_music_model"] = "minimax:music-3.0"
    assert service.prompt_limit() == 2000


@pytest.mark.parametrize("service_id", SERVICE_IDS)
def test_the_free_account_check_counts_only_working_accounts(service_id):
    scenario = SCENARIOS[service_id]
    _choose(service_id)
    accounts = {**scenario.working, **scenario.broken}
    with (
        patch.object(
            useapi_audio.requests, "get", return_value=_response(accounts)
        ) as get,
        patch.object(useapi_audio.requests, "post") as post,
    ):
        assert useapi_music.test_connection() == 1
    assert get.call_args.args[0] == scenario.accounts_url
    post.assert_not_called()


@pytest.mark.parametrize("service_id", SERVICE_IDS)
def test_no_working_account_is_a_certain_failure(service_id):
    scenario = SCENARIOS[service_id]
    _choose(service_id)
    for answer in (
        _response({}),
        _response(scenario.broken),
        _response({"error": "No accounts"}, 404),
    ):
        with patch.object(useapi_audio.requests, "get", return_value=answer):
            with pytest.raises(useapi_music.UseAPIMusicAccessError, match="No working"):
                useapi_music.validate_generation_access()


def test_a_benched_tempolor_account_does_not_count_but_a_past_pause_does():
    _choose("tempolor")
    accounts = {
        "u1": {"user_id": "u1", "benchedUntil": "2000-01-01T00:00:00.000Z"},
        "u2": {"user_id": "u2", "benchedUntil": "2999-01-01T00:00:00.000Z"},
        "u3": {"user_id": "u3", "benchedUntil": "not a time"},
    }
    with patch.object(useapi_audio.requests, "get", return_value=_response(accounts)):
        assert useapi_music.test_connection() == 1


def test_minimax_accounts_without_music_support_do_not_count():
    _choose("minimax")
    accounts = {
        "1": {"account": "1", "supportMusic": False},
        "2": {"account": "2", "supportMusic": True},
    }
    with patch.object(useapi_audio.requests, "get", return_value=_response(accounts)):
        assert useapi_music.test_connection() == 1


@pytest.mark.parametrize("service_id", SERVICE_IDS)
def test_emails_never_reach_errors_or_logs(service_id, tmp_path, fit):
    scenario = SCENARIOS[service_id]
    # ACE Music ids and every service's failure text can hold an account email.
    failed = {**scenario.failed, "error": "declined for user@email.com"}
    messages = []
    sink = useapi_music.logger.add(messages.append, level="DEBUG")
    try:
        run = _fails(service_id, tmp_path, gets=[*scenario.pre(), _response(failed)])
    finally:
        useapi_music.logger.remove(sink)
    text = str(run.error) + run.error.job_id + "".join(str(m) for m in messages)
    assert "user@email.com" not in text
    assert "owner@email.com" not in text and "%40" not in text


def test_the_connection_check_never_logs_an_account_email():
    _choose("mureka")
    messages = []
    sink = useapi_music.logger.add(messages.append, level="DEBUG")
    try:
        accounts = {"111": {"account": "111", "email": "owner@email.com"}}
        with patch.object(useapi_audio.requests, "get", return_value=_response(accounts)):
            assert useapi_music.test_connection() == 1
    finally:
        useapi_music.logger.remove(sink)
    assert "owner@email.com" not in "".join(str(m) for m in messages)


def test_an_unknown_model_of_a_new_service_is_refused_before_any_request(tmp_path):
    with (
        patch.object(useapi_audio.requests, "get") as get,
        patch.object(useapi_audio.requests, "post") as post,
    ):
        for unknown in ("acemusic:v1", "mureka:V10", "minimax:music-1", "tempolor:v4.8"):
            config.app["useapi_music_model"] = unknown
            with pytest.raises(useapi_music.UseAPIMusicError, match="useapi_music_model"):
                useapi_music.generate_bgm("v.mp4", str(tmp_path / "o.mp3"), 10, "x")
    get.assert_not_called()
    post.assert_not_called()
