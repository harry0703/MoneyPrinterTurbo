"""useapi.net audio client: Kling TTS, Google Vids speech, retries and downloads.

Every request is mocked; nothing reaches the network.
"""

import os
from types import SimpleNamespace
from unittest.mock import patch

import pytest
import requests

from app.config import config
from app.providers.tts import useapi as useapi_tts
from app.services import useapi_audio


TOKEN = "user:1234-useapi-test-token"
KLING_AUDIO_URL = "https://s21-kling.klingai.com/tts/voice.mp3"


def _response(payload=None, status_code=200, headers=None, chunks=None):
    return SimpleNamespace(
        status_code=status_code,
        headers=headers or {},
        json=lambda: payload,
        iter_content=lambda chunk_size: iter(chunks or []),
        close=lambda: None,
    )


@pytest.fixture(autouse=True)
def restore_config():
    original_app = dict(config.app)
    original_proxy = dict(config.proxy)
    config.app.update(
        {
            "useapi_api_token": TOKEN,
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


def test_token_prefers_config_then_useapi_environment():
    with patch.dict(os.environ, {"USEAPI_TOKEN": "environment-token"}, clear=False):
        assert useapi_audio.get_api_key() == TOKEN
        config.app["useapi_api_token"] = "   "
        assert useapi_audio.get_api_key() == "environment-token"
        os.environ["USEAPI_TOKEN"] = ""
        assert useapi_audio.get_api_key() == ""
        assert useapi_audio.is_enabled() is False
        # A malformed setting is an error, not a reason to use another token;
        # the settings page reports the provider as not configured.
        os.environ["USEAPI_TOKEN"] = "environment-token"
        config.app["useapi_api_token"] = ["token"]
        assert useapi_audio.get_api_key() == ""


def test_missing_token_is_reported_before_any_request():
    config.app["useapi_api_token"] = ""
    with (
        patch.dict(os.environ, {"USEAPI_TOKEN": ""}, clear=False),
        patch.object(useapi_audio.requests, "post") as post,
    ):
        with pytest.raises(useapi_audio.UseAPIAudioError, match="API token"):
            useapi_tts.kling_tts("Hello.", "voice_1", "/tmp/unused.mp3")
    post.assert_not_called()


def test_kling_tts_submits_speaker_speed_emotion_and_downloads_the_mp3(tmp_path):
    output = tmp_path / "speech.mp3"
    submit = _response(
        {
            "resource": KLING_AUDIO_URL,
            "status": 99,
            "status_name": "succeed",
            "status_final": True,
        }
    )
    with (
        patch.object(useapi_audio.requests, "post", return_value=submit) as post,
        patch.object(
            useapi_audio.requests, "get", return_value=_response(chunks=[b"ID3", b"mp3"])
        ) as get,
    ):
        useapi_tts.kling_tts(
            "Hello world.", "voice_1", str(output), speed=1.3, emotion="happy"
        )

    assert output.read_bytes() == b"ID3mp3"
    url = post.call_args.args[0]
    kwargs = post.call_args.kwargs
    assert url == "https://api.useapi.net/v1/kling/tts/create"
    assert kwargs["json"] == {
        "speakerId": "voice_1",
        "text": "Hello world.",
        "speed": 1.3,
        "emotion": "happy",
    }
    assert kwargs["headers"]["Authorization"] == f"Bearer {TOKEN}"
    assert kwargs["headers"]["User-Agent"] == "MoneyPrinterTurbo-useapi/1.0"
    assert kwargs["allow_redirects"] is False
    # The Kling CDN link is signed: it gets the User-Agent, never the token.
    assert get.call_args.args[0] == KLING_AUDIO_URL
    assert "Authorization" not in get.call_args.kwargs["headers"]
    assert get.call_args.kwargs["headers"]["User-Agent"] == "MoneyPrinterTurbo-useapi/1.0"


def test_kling_tts_without_emotion_omits_it_and_clamps_speed(tmp_path):
    submit = _response({"resource": KLING_AUDIO_URL, "status_name": "succeed"})
    with (
        patch.object(useapi_audio.requests, "post", return_value=submit) as post,
        patch.object(useapi_audio.requests, "get", return_value=_response(chunks=[b"a"])),
    ):
        useapi_tts.kling_tts("Hi.", "voice_1", str(tmp_path / "a.mp3"), speed=3.0)
    assert post.call_args.kwargs["json"] == {
        "speakerId": "voice_1",
        "text": "Hi.",
        "speed": 2.0,
    }
    assert useapi_tts.kling_speed(0.5) == 0.8
    assert useapi_tts.kling_speed("bad") == 1.0
    assert useapi_tts.kling_speed(float("nan")) == 1.0


def test_busy_accounts_wait_and_submit_again(tmp_path):
    busy = _response({"error": "all accounts busy"}, 429, {"Retry-After": "7"})
    done = _response({"resource": KLING_AUDIO_URL, "status_name": "succeed"})
    with (
        patch.object(useapi_audio.requests, "post", side_effect=[busy, busy, done]) as post,
        patch.object(useapi_audio.requests, "get", return_value=_response(chunks=[b"a"])),
    ):
        useapi_tts.kling_tts("Hi.", "voice_1", str(tmp_path / "a.mp3"))
    assert post.call_count == 3
    assert [call.args[0] for call in useapi_audio.time.sleep.call_args_list] == [7.0, 7.0]


def test_busy_accounts_give_up_after_the_retry_limit():
    busy = _response({"error": "all accounts busy"}, 429)
    with patch.object(useapi_audio.requests, "post", return_value=busy) as post:
        with pytest.raises(useapi_audio.UseAPIAudioError, match="busy"):
            useapi_tts.kling_tts("Hi.", "voice_1", "/tmp/unused.mp3")
    assert post.call_count == useapi_audio.MAX_SUBMIT_BUSY_RETRIES + 1


@pytest.mark.parametrize(
    "failure",
    [
        requests.exceptions.ReadTimeout("read timed out"),
        requests.exceptions.ConnectionError("connection dropped"),
    ],
)
def test_an_ambiguous_submission_is_never_sent_twice(failure):
    with patch.object(useapi_audio.requests, "post", side_effect=failure) as post:
        with pytest.raises(useapi_audio.UseAPIAudioUnconfirmedError):
            useapi_tts.vids_speech("Hello.", "Holt", "/tmp/unused.wav")
    post.assert_called_once()


def test_server_errors_and_redirects_are_unconfirmed_and_not_retried():
    for response in (
        _response({"error": "Service busy (CM_EXT.POther)"}, 500),
        _response({}, 302, {"Location": "https://elsewhere.example"}),
    ):
        with patch.object(useapi_audio.requests, "post", return_value=response) as post:
            with pytest.raises(useapi_audio.UseAPIAudioUnconfirmedError):
                useapi_tts.kling_tts("Hi.", "voice_1", "/tmp/unused.mp3")
        post.assert_called_once()


def test_a_rejected_request_reports_the_api_error_without_the_token():
    rejected = _response({"error": f"bad speakerId for {TOKEN}"}, 400)
    with patch.object(useapi_audio.requests, "post", return_value=rejected):
        with pytest.raises(useapi_audio.UseAPIAudioError) as caught:
            useapi_tts.kling_tts("Hi.", "voice_1", "/tmp/unused.mp3")
    assert "HTTP 400" in str(caught.value)
    assert TOKEN not in str(caught.value)
    assert caught.value.status_code == 400
    assert not isinstance(caught.value, useapi_audio.UseAPIAudioUnconfirmedError)


def test_kling_failure_status_in_a_200_answer_is_an_error():
    failed = _response({"status_name": "failed", "error": "text rejected"})
    with patch.object(useapi_audio.requests, "post", return_value=failed):
        with pytest.raises(useapi_audio.UseAPIAudioError, match="text rejected"):
            useapi_tts.kling_tts("Hi.", "voice_1", "/tmp/unused.mp3")


def test_kling_voice_list_keeps_speaker_ids_names_and_enabled_emotions():
    payload = {
        "ttsList": [
            {
                "name": "Narrator",
                "speakerId": "voice_1",
                "emotions": [
                    {"name": "Happy", "key": "happy", "enable": True},
                    {"name": "Sad", "key": "sad", "enable": False},
                ],
            },
            {"name": "Duplicate", "speakerId": "voice_1"},
            {"name": "Bad", "speakerId": "has:colon"},
            {"name": "", "speakerId": "voice_2", "emotions": []},
            "not a voice",
        ]
    }
    with patch.object(
        useapi_audio.requests, "get", return_value=_response(payload)
    ) as get:
        voices = useapi_tts.kling_voices(TOKEN)
    assert voices == [
        {"speaker_id": "voice_1", "name": "Narrator", "emotions": ["happy"]},
        {"speaker_id": "voice_2", "name": "voice_2", "emotions": []},
    ]
    assert get.call_args.args[0] == "https://api.useapi.net/v1/kling/tts/voices"
    assert get.call_args.kwargs["headers"]["User-Agent"] == "MoneyPrinterTurbo-useapi/1.0"


def test_the_kling_catalog_is_a_complete_list_or_none():
    entry = {"speakerId": "voice_1", "name": "Narrator"}
    for answer, expected in (
        (_response({"ttsList": [entry]}), ["useapi-kling:voice_1:Narrator"]),
        (_response({"ttsList": []}), []),
        (_response({"error": "down"}, 503), None),
        (_response({"error": "Unauthorized"}, 401), None),
        (_response({"unexpected": True}), None),
    ):
        with patch.object(useapi_audio.requests, "get", return_value=answer) as get:
            catalog = useapi_tts.get_kling_voice_catalog(TOKEN)
        # The creation page waits for this request, so it is never repeated.
        get.assert_called_once()
        voices = None if catalog is None else [useapi_tts.kling_voice_id(v) for v in catalog]
        assert voices == expected
    with patch.object(useapi_audio.requests, "get") as get:
        assert useapi_tts.get_kling_voice_catalog("") is None
    get.assert_not_called()


def test_read_requests_retry_transient_errors_but_not_rejections():
    with patch.object(
        useapi_audio.requests,
        "get",
        side_effect=[
            requests.exceptions.ConnectionError("down"),
            _response({"error": "busy"}, 503),
            _response({"accounts": []}),
        ],
    ) as get:
        assert useapi_audio.get_json("https://api.useapi.net/v1/x", TOKEN) == {"accounts": []}
    assert get.call_count == 3

    with patch.object(
        useapi_audio.requests, "get", return_value=_response({"error": "Unauthorized"}, 401)
    ) as get:
        with pytest.raises(useapi_audio.UseAPIAudioError) as caught:
            useapi_audio.get_json("https://api.useapi.net/v1/x", TOKEN)
    get.assert_called_once()
    assert caught.value.status_code == 401


def test_vids_speech_sync_answer_downloads_the_media_with_the_token(tmp_path):
    output = tmp_path / "speech.wav"
    media_id = "user:12345-user@example.com-audio:eyJ1"
    completed = _response(
        {
            "jobid": "j1-u12345-email:user@example.com-bot:google-vids",
            "type": "speech",
            "status": "completed",
            "result": {"mediaId": media_id, "duration": 6.1},
        }
    )
    with (
        patch.object(useapi_audio.requests, "post", return_value=completed) as post,
        patch.object(
            useapi_audio.requests, "get", return_value=_response(chunks=[b"RIFF", b"wav"])
        ) as get,
    ):
        useapi_tts.vids_speech("Welcome back.", "charon", str(output))

    assert output.read_bytes() == b"RIFFwav"
    assert post.call_args.args[0] == "https://api.useapi.net/v1/google-vids/speech"
    # A voice id is accepted and sent as its Vids name.
    assert post.call_args.kwargs["json"] == {"script": "Welcome back.", "voice": "Holt"}
    assert get.call_args.args[0] == (
        "https://api.useapi.net/v1/google-vids/media/"
        "user%3A12345-user%40example.com-audio%3AeyJ1"
    )
    assert get.call_args.kwargs["headers"]["Authorization"] == f"Bearer {TOKEN}"


def test_vids_speech_still_running_after_the_sync_wait_is_polled(tmp_path):
    job_id = "j2-u12345-email:user@example.com-bot:google-vids"
    accepted = _response({"jobid": job_id, "status": "processing"}, 202)
    polls = [
        _response({"jobid": job_id, "status": "processing"}),
        _response(
            {"jobid": job_id, "status": "completed", "result": {"mediaId": "m:1"}}
        ),
        _response(chunks=[b"RIFF"]),
    ]
    with (
        patch.object(useapi_audio.requests, "post", return_value=accepted) as post,
        patch.object(useapi_audio.requests, "get", side_effect=polls) as get,
    ):
        useapi_tts.vids_speech("Hello.", "Kaci", str(tmp_path / "s.wav"))
    post.assert_called_once()
    urls = [call.args[0] for call in get.call_args_list]
    assert urls[0] == (
        "https://api.useapi.net/v1/google-vids/jobs/"
        "j2-u12345-email%3Auser%40example.com-bot%3Agoogle-vids"
    )
    assert urls[2] == "https://api.useapi.net/v1/google-vids/media/m%3A1"


def test_vids_speech_failed_job_and_refusal_are_errors():
    job_id = "j3"
    with (
        patch.object(
            useapi_audio.requests,
            "post",
            return_value=_response({"jobid": job_id, "status": "processing"}, 202),
        ),
        patch.object(
            useapi_audio.requests,
            "get",
            return_value=_response(
                {"jobid": job_id, "status": "failed", "error": {"code": 422}}
            ),
        ),
    ):
        with pytest.raises(useapi_audio.UseAPIAudioError, match="job failed"):
            useapi_tts.vids_speech("Hello.", "Kaci", "/tmp/unused.wav")

    refused = _response(
        {"error": {"code": 422, "message": "Google refused this request"}}, 422
    )
    with patch.object(useapi_audio.requests, "post", return_value=refused) as post:
        with pytest.raises(useapi_audio.UseAPIAudioError, match="Google refused"):
            useapi_tts.vids_speech("Hello.", "Kaci", "/tmp/unused.wav")
    post.assert_called_once()


def test_vids_speech_rejects_unknown_voices_and_long_text_before_any_request():
    with patch.object(useapi_audio.requests, "post") as post:
        with pytest.raises(useapi_audio.UseAPIAudioError, match="Unknown"):
            useapi_tts.vids_speech("Hello.", "Bob", "/tmp/unused.wav")
        with pytest.raises(useapi_audio.UseAPIAudioError, match="2500"):
            useapi_tts.vids_speech("a" * 2501, "Holt", "/tmp/unused.wav")
    post.assert_not_called()


def test_vids_voice_catalog_has_the_30_vids_voices():
    assert len(useapi_tts.VIDS_VOICES) == 30
    assert len({name for name, _, _ in useapi_tts.VIDS_VOICES}) == 30
    assert useapi_tts.vids_voice_name("NYLA") == "Nyla"
    assert useapi_tts.vids_voice_name("Achernar") == "Nyla"
    assert "Holt" in {n for n, _, _ in useapi_tts.VIDS_VOICES}


def test_polling_retries_transient_errors_then_gives_up_unconfirmed():
    with patch.object(
        useapi_audio.requests,
        "get",
        side_effect=requests.exceptions.ConnectionError("down"),
    ) as get:
        with pytest.raises(useapi_audio.UseAPIAudioUnconfirmedError) as caught:
            useapi_audio.wait_for_job("https://api.useapi.net/v1/x/jobs/1", TOKEN, "1")
    assert get.call_count == useapi_audio.MAX_POLL_RETRIES + 1
    assert caught.value.job_id == "1"


def test_polling_an_unknown_status_is_unconfirmed():
    with patch.object(
        useapi_audio.requests, "get", return_value=_response({"status": "mystery"})
    ):
        with pytest.raises(useapi_audio.UseAPIAudioUnconfirmedError, match="unknown"):
            useapi_audio.wait_for_job("https://api.useapi.net/v1/x/jobs/1", TOKEN, "1")


def test_download_retries_the_same_link_and_rejects_oversized_files(tmp_path):
    output = tmp_path / "a.mp3"
    with patch.object(
        useapi_audio.requests,
        "get",
        side_effect=[_response(status_code=503), _response(chunks=[b"ok"])],
    ) as get:
        useapi_audio.download(KLING_AUDIO_URL, str(output))
    assert output.read_bytes() == b"ok"
    assert get.call_count == 2
    assert get.call_args_list[0].args == get.call_args_list[1].args

    with (
        patch.object(useapi_audio, "MAX_AUDIO_BYTES", 3),
        patch.object(
            useapi_audio.requests, "get", return_value=_response(chunks=[b"ab", b"cd"])
        ),
    ):
        with pytest.raises(useapi_audio.UseAPIAudioError, match="exceeds"):
            useapi_audio.download(KLING_AUDIO_URL, str(tmp_path / "big.mp3"))
    assert not (tmp_path / "big.mp3").exists()
    assert not [name for name in os.listdir(tmp_path) if name.startswith(".useapi-audio-")]


def test_useapi_download_requires_a_token():
    with pytest.raises(useapi_audio.UseAPIAudioError, match="token"):
        useapi_audio.download(
            "https://api.useapi.net/v1/google-vids/media/x", "/tmp/unused.wav"
        )


def test_split_script_keeps_short_scripts_whole():
    assert useapi_tts.split_script("  One. Two.  ", lambda chunk: True) == ["One. Two."]
    assert useapi_tts.split_script("   ", lambda chunk: True) == []


def test_split_script_packs_whole_sentences_in_order():
    text = "First sentence here. Second one! Third? 第四句。第五句。"
    chunks = useapi_tts.split_script(text, lambda chunk: len(chunk) <= 25)
    assert chunks == ["First sentence here.", "Second one! Third? 第四句。", "第五句。"]
    assert all(len(chunk) <= 25 for chunk in chunks)
    assert "".join(chunk.replace(" ", "") for chunk in chunks) == text.replace(" ", "")


def test_split_script_breaks_an_overlong_sentence_at_clauses_then_characters():
    text = "alpha beta, gamma delta, epsilon zeta. " + "x" * 30
    chunks = useapi_tts.split_script(text, lambda chunk: len(chunk) <= 12)
    assert all(0 < len(chunk) <= 12 for chunk in chunks)
    assert "".join(chunks).replace(" ", "") == text.replace(" ", "")


def test_ascii_marks_inside_numbers_do_not_split_a_sentence_or_clause():
    sentences = useapi_tts._pieces(
        "Growth was 3.5 percent. Sales hit 10,000 units! Version 2.0; ok?", useapi_tts._SENTENCE_END
    )
    assert sentences == [
        "Growth was 3.5 percent. ",
        "Sales hit 10,000 units! ",
        "Version 2.0; ",
        "ok?",
    ]
    clauses = useapi_tts._pieces("Sales hit 10,000 units, at 3:30 pm: done", useapi_tts._CLAUSE_END)
    assert clauses == ["Sales ", "hit ", "10,000 ", "units, ", "at ", "3:30 ", "pm: ", "done"]
    # A closing quote may sit between the mark and the space.
    assert useapi_tts._pieces('He said "stop." Then left', useapi_tts._SENTENCE_END) == [
        'He said "stop." ',
        "Then left",
    ]
    chunks = useapi_tts.split_script(
        "It grew 3.5 percent in 10,000 homes", lambda chunk: len(chunk) <= 20
    )
    assert any("3.5" in chunk for chunk in chunks)
    assert any("10,000" in chunk for chunk in chunks)


def test_cjk_marks_still_end_sentences_and_clauses_without_a_space():
    assert useapi_tts._pieces("你好，世界。再见！好", useapi_tts._SENTENCE_END) == [
        "你好，世界。",
        "再见！",
        "好",
    ]
    assert useapi_tts._pieces("你好，世界：再见、好", useapi_tts._CLAUSE_END) == [
        "你好，",
        "世界：",
        "再见、",
        "好",
    ]


EMAIL_JOB_ID = "j1-u12345-email:someone@example.com-bot:google-vids"


def test_safe_job_id_masks_plain_and_url_encoded_emails():
    assert useapi_audio.safe_job_id(EMAIL_JOB_ID) == (
        "j1-u12345-email:***-bot:google-vids"
    )
    encoded = useapi_audio.path_segment(EMAIL_JOB_ID)
    assert "someone" not in useapi_audio.safe_text(f"GET /jobs/{encoded}")
    assert useapi_audio.safe_job_id("") == ""
    assert useapi_audio.safe_text("no address here") == "no address here"
    error = useapi_audio.UseAPIAudioError(f"failed: id={EMAIL_JOB_ID}", job_id=EMAIL_JOB_ID)
    assert "someone@example.com" not in str(error)
    assert error.job_id == "j1-u12345-email:***-bot:google-vids"


def test_vids_job_logs_and_errors_never_contain_the_account_email(tmp_path):
    messages = []
    sink = useapi_audio.logger.add(messages.append, level="DEBUG")
    try:
        # A failed job record.
        with (
            patch.object(
                useapi_audio.requests,
                "post",
                return_value=_response({"jobid": EMAIL_JOB_ID, "status": "processing"}, 202),
            ),
            patch.object(
                useapi_audio.requests,
                "get",
                return_value=_response(
                    {
                        "jobid": EMAIL_JOB_ID,
                        "status": "failed",
                        "error": {"message": "someone@example.com has no speech left"},
                    }
                ),
            ) as get,
        ):
            with pytest.raises(useapi_audio.UseAPIAudioError) as failed:
                useapi_tts.vids_speech("Hello.", "Kaci", str(tmp_path / "a.wav"))
        # The raw id is still what the API is asked for.
        assert "someone%40example.com" in get.call_args.args[0]

        # Polling that keeps failing, and a download that keeps failing.
        with patch.object(
            useapi_audio.requests,
            "get",
            side_effect=requests.exceptions.ConnectionError(
                f"https://api.useapi.net/v1/google-vids/jobs/"
                f"{useapi_audio.path_segment(EMAIL_JOB_ID)}"
            ),
        ):
            with pytest.raises(useapi_audio.UseAPIAudioUnconfirmedError) as unconfirmed:
                useapi_audio.wait_for_job(
                    "https://api.useapi.net/v1/google-vids/jobs/x", TOKEN, EMAIL_JOB_ID
                )
            with pytest.raises(useapi_audio.UseAPIAudioError) as download:
                useapi_audio.download(
                    "https://api.useapi.net/v1/google-vids/media/x",
                    str(tmp_path / "b.wav"),
                    api_token=TOKEN,
                    job_id=EMAIL_JOB_ID,
                )
    finally:
        useapi_audio.logger.remove(sink)

    errors = [failed.value, unconfirmed.value, download.value]
    text = " ".join(str(error) for error in errors) + "".join(map(str, messages))
    text += " ".join(error.job_id for error in errors)
    assert messages
    assert "someone" not in text
    assert "email:***" in text


def test_a_json_array_answer_is_read_under_the_key_the_service_names():
    answer = useapi_audio.check_submission(
        _response([{"musicId": "m1"}], 201), TOKEN, "music", list_key="tracks"
    )
    assert answer == {"tracks": [{"musicId": "m1"}]}
    # Without a key an array is still an unexpected answer, never retried.
    with pytest.raises(useapi_audio.UseAPIAudioUnconfirmedError):
        useapi_audio.check_submission(_response([{"musicId": "m1"}], 201), TOKEN, "music")


def test_an_accepted_status_keeps_its_body_and_other_statuses_still_fail():
    body = {"code": 418, "jobs": ["job-1"]}
    accepted = frozenset({418})
    assert useapi_audio.check_submission(
        _response(body, 418), TOKEN, "music", accepted_statuses=accepted
    ) == body
    with pytest.raises(useapi_audio.UseAPIAudioError, match="HTTP 422"):
        useapi_audio.check_submission(
            _response({"error": "no"}, 422), TOKEN, "music", accepted_statuses=accepted
        )
    with pytest.raises(useapi_audio.UseAPIAudioError, match="HTTP 418"):
        useapi_audio.check_submission(_response(body, 418), TOKEN, "music")


def test_a_job_is_polled_with_the_classifier_of_its_service():
    def classify(record):
        return {0: "active", 2: "completed", 3: "failed"}.get(record["status"], "unknown")

    records = [{"status": 0}, {"status": 2, "url": "x"}]
    with patch.object(
        useapi_audio.requests, "get", side_effect=[_response(r) for r in records]
    ) as get:
        done = useapi_audio.wait_for_job("https://api.useapi.net/v1/x/jobs/1", TOKEN, "1", classify)
    assert done == records[1]
    assert get.call_count == 2
    with patch.object(
        useapi_audio.requests, "get", return_value=_response({"status": 3})
    ):
        assert useapi_audio.wait_for_job("https://api.useapi.net/v1/x/jobs/1", TOKEN, "1", classify) is None
    with patch.object(
        useapi_audio.requests, "get", return_value=_response({"status": 7})
    ):
        with pytest.raises(useapi_audio.UseAPIAudioUnconfirmedError, match="unknown job status"):
            useapi_audio.wait_for_job("https://api.useapi.net/v1/x/jobs/1", TOKEN, "1", classify)


MINIMAX_AUDIO_URL = "https://cdn.hailuoai.video/audio/speech.mp3"
MUREKA_AUDIO_URL = "https://static-cos.mureka.ai/cos-prod/tts-v2/speech.mp3"


def test_minimax_speech_submits_voice_model_and_speed_and_downloads_the_mp3(tmp_path):
    output = tmp_path / "speech.mp3"
    answer = _response(
        {"audio_id": "user:1-minimax:2-audio:3", "audio_url": MINIMAX_AUDIO_URL, "subtitles": []}
    )
    with (
        patch.object(useapi_audio.requests, "post", return_value=answer) as post,
        patch.object(
            useapi_audio.requests, "get", return_value=_response(chunks=[b"ID3", b"mp3"])
        ) as get,
    ):
        useapi_tts.minimax_speech(
            "Hello world.", "voice_9", str(output), speed=1.3, account="acc-1"
        )

    assert output.read_bytes() == b"ID3mp3"
    assert post.call_args.args[0] == "https://api.useapi.net/v1/minimax/speech/create-mp3"
    assert post.call_args.kwargs["json"] == {
        "text": "Hello world.",
        "voice_id": "voice_9",
        "model": "speech-2.8-hd",
        "speed": 1.3,
        "account": "acc-1",
    }
    assert post.call_args.kwargs["headers"]["Authorization"] == f"Bearer {TOKEN}"
    assert post.call_args.kwargs["allow_redirects"] is False
    # The CDN link is not useapi.net: it never receives the token.
    assert get.call_args.args[0] == MINIMAX_AUDIO_URL
    assert "Authorization" not in get.call_args.kwargs["headers"]


def test_minimax_speed_stays_in_the_documented_range():
    assert useapi_tts.minimax_speed(0.2) == 0.5
    assert useapi_tts.minimax_speed(3.0) == 2.0
    assert useapi_tts.minimax_speed(1.25) == 1.25
    assert useapi_tts.minimax_speed("bad") == 1.0
    assert useapi_tts.minimax_speed(float("nan")) == 1.0


def test_minimax_speech_rejects_bad_input_before_any_request():
    with patch.object(useapi_audio.requests, "post") as post:
        with pytest.raises(useapi_audio.UseAPIAudioError, match="3000"):
            useapi_tts.minimax_speech("a" * 3001, "voice_1", "/tmp/unused.mp3")
        with pytest.raises(useapi_audio.UseAPIAudioError, match="needs text"):
            useapi_tts.minimax_speech("Hi.", "", "/tmp/unused.mp3")
    post.assert_not_called()


def test_minimax_busy_account_honours_retry_after_then_submits_again(tmp_path):
    busy = _response({"error": "maximum number of speech generations", "code": 429}, 429, {"Retry-After": "4"})
    done = _response({"audio_url": MINIMAX_AUDIO_URL})
    with (
        patch.object(useapi_audio.requests, "post", side_effect=[busy, done]) as post,
        patch.object(useapi_audio.requests, "get", return_value=_response(chunks=[b"a"])),
    ):
        useapi_tts.minimax_speech("Hi.", "voice_1", str(tmp_path / "a.mp3"))
    assert post.call_count == 2
    assert [call.args[0] for call in useapi_audio.time.sleep.call_args_list] == [4.0]


@pytest.mark.parametrize(
    "answer",
    [
        _response({"error": "minimax did not finish within 90 seconds", "code": 504}, 504),
        _response({"audio_id": "x"}),
        _response({"audio_url": "not a link"}),
        SimpleNamespace(
            status_code=200, headers={}, close=lambda: None,
            json=lambda: (_ for _ in ()).throw(ValueError("cut off")),
        ),
    ],
)
def test_a_minimax_answer_that_may_hide_an_accepted_request_is_never_sent_twice(answer):
    with patch.object(useapi_audio.requests, "post", return_value=answer) as post:
        with pytest.raises(useapi_audio.UseAPIAudioUnconfirmedError):
            useapi_tts.minimax_speech("Hi.", "voice_1", "/tmp/unused.mp3")
    post.assert_called_once()


def test_minimax_out_of_credits_is_a_plain_rejection_without_the_token():
    rejected = _response({"error": f"Insufficient credits {TOKEN}"}, 412)
    with patch.object(useapi_audio.requests, "post", return_value=rejected) as post:
        with pytest.raises(useapi_audio.UseAPIAudioError) as caught:
            useapi_tts.minimax_speech("Hi.", "voice_1", "/tmp/unused.mp3")
    post.assert_called_once()
    assert "Insufficient credits" in str(caught.value)
    assert TOKEN not in str(caught.value)
    assert not isinstance(caught.value, useapi_audio.UseAPIAudioUnconfirmedError)


MINIMAX_ACCOUNTS = "https://api.useapi.net/v1/minimax/accounts"
MUREKA_ACCOUNTS = "https://api.useapi.net/v1/mureka/accounts"


def _minimax_accounts():
    return _response({"acc-1": {"account": "acc-1", "supportAudio": True}})


def _mureka_accounts():
    return _response({"acc-1": {"account": "acc-1"}})


def _minimax_config(languages=("English", "Italian")):
    return _response({"voice_tag_language": [{"tag_name": name} for name in languages]})


def _minimax_voice(voice_id, name, *tags):
    return {"voice_id": voice_id, "voice_name": name, "tag_list": list(tags)}


def test_minimax_voice_list_reads_every_page_with_language_and_gender():
    pages = [
        _minimax_accounts(),
        _minimax_config(),
        _response(
            {
                "voice_list": [
                    _minimax_voice("v1", "Deep Storyteller", "English", "Male", "Adult"),
                    _minimax_voice("v2", "Calm Guide", "Italian", "Calm"),
                    _minimax_voice("bad:id", "Colon"),
                    {"voice_name": "No id"},
                ],
                "has_more": True,
            }
        ),
        _response(
            {
                "voice_list": [
                    _minimax_voice("v1", "Duplicate", "English"),
                    _minimax_voice("v3", "Plain"),
                ],
                "has_more": False,
            }
        ),
    ]
    with patch.object(useapi_audio.requests, "get", side_effect=pages) as get:
        catalog = useapi_tts.get_minimax_voice_catalog(TOKEN)

    assert [call.args[0] for call in get.call_args_list] == [
        MINIMAX_ACCOUNTS,
        "https://api.useapi.net/v1/minimax/speech/config/?account=acc-1",
        "https://api.useapi.net/v1/minimax/speech/voices/?page=1&page_size=500&account=acc-1",
        "https://api.useapi.net/v1/minimax/speech/voices/?page=2&page_size=500&account=acc-1",
    ]
    assert [useapi_tts.minimax_voice_id(entry) for entry in catalog] == [
        "useapi-minimax:v1:Deep Storyteller (English)-Male",
        "useapi-minimax:v2:Calm Guide (Italian)",
        "useapi-minimax:v3:Plain",
    ]
    assert useapi_tts.parse_minimax_voice_id(
        "useapi-minimax:v1:Deep Storyteller (English)-Male"
    ) == "v1"


def test_the_minimax_catalog_is_a_complete_list_or_none():
    page = _response({"voice_list": [_minimax_voice("v1", "A", "English")], "has_more": True})
    accounts = _minimax_accounts()
    for answers in (
        # The second page fails: the first page alone is never returned.
        [accounts, _minimax_config(), page, _response({"error": "down"}, 503)],
        # A page that promises more and returns nothing cannot be completed.
        [accounts, _minimax_config(), _response({"voice_list": [], "has_more": True})],
        [accounts, _response({"error": "down"}, 503)],
        [accounts, _response({"unexpected": True})],
        [accounts, _minimax_config(), _response({"unexpected": True})],
        [_response({"error": "down"}, 503)],
        [_response({"unexpected": True})],
        # No working account: nothing else is requested.
        [_response({"x": {"account": "x", "error": "re-link"}})],
        [_response({"x": {"account": "x", "supportAudio": False}})],
        [_response({"error": "none"}, 404)],
    ):
        with patch.object(useapi_audio.requests, "get", side_effect=answers):
            assert useapi_tts.get_minimax_voice_catalog(TOKEN) is None
    empty = [accounts, _minimax_config(), _response({"voice_list": [], "has_more": False})]
    with patch.object(useapi_audio.requests, "get", side_effect=empty):
        assert useapi_tts.get_minimax_voice_catalog(TOKEN) == []
    with patch.object(useapi_audio.requests, "get") as get:
        assert useapi_tts.get_minimax_voice_catalog("") is None
    get.assert_not_called()


def test_a_minimax_voice_list_that_never_ends_fails():
    forever = [_minimax_accounts(), _minimax_config()] + [
        _response({"voice_list": [_minimax_voice(f"v{i}", "A")], "has_more": True})
        for i in range(useapi_tts.VOICE_LIST_MAX_PAGES)
    ]
    with patch.object(useapi_audio.requests, "get", side_effect=forever):
        assert useapi_tts.get_minimax_voice_catalog(TOKEN) is None


def test_mureka_speech_runs_as_a_job_and_downloads_the_mp3(tmp_path):
    output = tmp_path / "speech.mp3"
    job_id = "j9-u777-a12345-bot:mureka"
    created = _response({"jobid": job_id, "verb": "speech", "status": "created"}, 201)
    polls = [
        _response({"jobid": job_id, "status": "created"}),
        _response(
            {
                "jobid": job_id,
                "status": "completed",
                "response": {"mp3_url": MUREKA_AUDIO_URL, "duration_milliseconds": 5000},
            }
        ),
        _response(chunks=[b"ID3", b"mp3"]),
    ]
    with (
        patch.object(useapi_audio.requests, "post", return_value=created) as post,
        patch.object(useapi_audio.requests, "get", side_effect=polls) as get,
    ):
        useapi_tts.mureka_speech("Hello world.", "12345", str(output), account="acc-1")

    assert output.read_bytes() == b"ID3mp3"
    post.assert_called_once()
    assert post.call_args.args[0] == "https://api.useapi.net/v1/mureka/speech"
    assert post.call_args.kwargs["json"] == {
        "text": "Hello world.",
        "voice_id": 12345,
        "async": True,
        "account": "acc-1",
    }
    urls = [call.args[0] for call in get.call_args_list]
    assert urls[0] == urls[1] == (
        "https://api.useapi.net/v1/mureka/jobs/j9-u777-a12345-bot%3Amureka"
    )
    assert urls[2] == MUREKA_AUDIO_URL
    assert "Authorization" not in get.call_args.kwargs["headers"]


def test_mureka_speech_accepts_a_finished_answer_without_polling(tmp_path):
    answer = _response({"jobid": "j1", "mp3_url": MUREKA_AUDIO_URL, "state": 3})
    with (
        patch.object(useapi_audio.requests, "post", return_value=answer),
        patch.object(
            useapi_audio.requests, "get", return_value=_response(chunks=[b"a"])
        ) as get,
    ):
        useapi_tts.mureka_speech("Hi.", "7", str(tmp_path / "a.mp3"))
    get.assert_called_once()
    assert get.call_args.args[0] == MUREKA_AUDIO_URL


def test_mureka_failed_job_missing_audio_and_bad_input_are_errors():
    job_id = "j2-u1-email:someone@example.com-bot:mureka"
    created = _response({"jobid": job_id, "status": "created"}, 201)
    for record, expected in (
        ({"status": "failed", "error": "Content policy violation"}, "job failed"),
        ({"status": "completed", "response": {}}, "without audio"),
    ):
        with (
            patch.object(useapi_audio.requests, "post", return_value=created),
            patch.object(useapi_audio.requests, "get", return_value=_response(record)),
        ):
            with pytest.raises(useapi_audio.UseAPIAudioError, match=expected) as caught:
                useapi_tts.mureka_speech("Hi.", "7", "/tmp/unused.mp3")
        assert "someone" not in str(caught.value)
        assert "someone" not in caught.value.job_id
    with patch.object(useapi_audio.requests, "post") as post:
        with pytest.raises(useapi_audio.UseAPIAudioError, match="5000"):
            useapi_tts.mureka_speech("a" * 5001, "7", "/tmp/unused.mp3")
        with pytest.raises(useapi_audio.UseAPIAudioError, match="Unknown Mureka voice"):
            useapi_tts.mureka_speech("Hi.", "not-a-number", "/tmp/unused.mp3")
        with pytest.raises(useapi_audio.UseAPIAudioError, match="needs text"):
            useapi_tts.mureka_speech(" ", "7", "/tmp/unused.mp3")
    post.assert_not_called()


@pytest.mark.parametrize(
    "answer",
    [
        _response({"status": "created"}, 201),
        _response({"error": "Session expired", "code": 500}, 500),
        _response({}, 302, {"Location": "https://elsewhere.example"}),
    ],
)
def test_a_mureka_answer_without_a_job_is_unconfirmed_and_not_sent_twice(answer):
    with patch.object(useapi_audio.requests, "post", return_value=answer) as post:
        with pytest.raises(useapi_audio.UseAPIAudioUnconfirmedError):
            useapi_tts.mureka_speech("Hi.", "7", "/tmp/unused.mp3")
    post.assert_called_once()


def test_mureka_voice_list_follows_last_id_while_more_is_true():
    first = {
        "list": [
            {"id": 101, "title": "Sarah", "language": "en"},
            {"id": 0, "title": "Bad id"},
            {"title": "No id"},
        ],
        "last_id": 555,
        "more": True,
    }
    second = {
        "list": [{"id": 101, "title": "Duplicate"}, {"id": 102, "title": "Michael"}],
        "last_id": 777,
    }
    with patch.object(
        useapi_audio.requests,
        "get",
        side_effect=[_mureka_accounts(), _response(first), _response(second)],
    ) as get:
        catalog = useapi_tts.get_mureka_voice_catalog(TOKEN)
    assert [call.args[0] for call in get.call_args_list] == [
        MUREKA_ACCOUNTS,
        "https://api.useapi.net/v1/mureka/speech/voices/?account=acc-1",
        "https://api.useapi.net/v1/mureka/speech/voices/?last_id=555&account=acc-1",
    ]
    assert [useapi_tts.mureka_voice_id(entry) for entry in catalog] == [
        "useapi-mureka:101:Sarah (en)",
        "useapi-mureka:102:Michael",
    ]
    assert useapi_tts.parse_mureka_voice_id("useapi-mureka:101:Sarah (en)") == "101"
    for bad in (None, "", "useapi-mureka:", "useapi-mureka:abc:X", "useapi-minimax:101:X"):
        assert useapi_tts.parse_mureka_voice_id(bad) == ""


def test_the_mureka_catalog_is_a_complete_list_or_none():
    more = _response({"list": [{"id": 1, "title": "A"}], "last_id": 5, "more": True})
    for answers in (
        [more, _response({"error": "down"}, 503)],
        # More pages promised but no new last_id to reach them.
        [more, _response({"list": [{"id": 2, "title": "B"}], "last_id": 5, "more": True})],
        [_response({"list": [], "more": True})],
        [_response({"unexpected": True})],
        [_response({"error": "Unauthorized"}, 401)],
    ):
        with patch.object(
            useapi_audio.requests, "get", side_effect=[_mureka_accounts(), *answers]
        ):
            assert useapi_tts.get_mureka_voice_catalog(TOKEN) is None
    # No working account: nothing else is requested.
    for answer in (
        _response({"x": {"account": "x", "error": "re-link"}}),
        _response({"error": "none"}, 404),
    ):
        with patch.object(useapi_audio.requests, "get", side_effect=[answer]) as get:
            assert useapi_tts.get_mureka_voice_catalog(TOKEN) is None
        get.assert_called_once()
    with patch.object(
        useapi_audio.requests,
        "get",
        side_effect=[_mureka_accounts(), _response({"list": []})],
    ):
        assert useapi_tts.get_mureka_voice_catalog(TOKEN) == []
    with patch.object(useapi_audio.requests, "get") as get:
        assert useapi_tts.get_mureka_voice_catalog("") is None
    get.assert_not_called()


TWO_MINIMAX_ACCOUNTS = {
    "broken": {"account": "broken", "error": "re-link the account"},
    "no-audio": {"account": "no-audio", "supportAudio": False},
    "first-ok": {"account": "first-ok", "supportAudio": True},
    "second-ok": {"account": "second-ok", "supportAudio": True},
}
TWO_MUREKA_ACCOUNTS = {
    "111": {"account": "111"},
    "222": {"account": "222"},
}


def test_several_minimax_accounts_name_the_working_one_in_the_list_and_the_speech(tmp_path):
    get_answers = [
        _response(TWO_MINIMAX_ACCOUNTS),
        _minimax_config(),
        _response({"voice_list": [_minimax_voice("v1", "A", "English")], "has_more": False}),
    ]
    with patch.object(useapi_audio.requests, "get", side_effect=get_answers) as get:
        assert useapi_tts.get_minimax_voice_catalog(TOKEN) is not None
    urls = [call.args[0] for call in get.call_args_list]
    assert urls[1].endswith("/speech/config/?account=first-ok")
    assert urls[2].endswith("&account=first-ok")

    answer = _response({"audio_url": MINIMAX_AUDIO_URL})
    with (
        patch.object(useapi_audio.requests, "post", return_value=answer) as post,
        patch.object(useapi_audio.requests, "get", return_value=_response(chunks=[b"a"])),
    ):
        useapi_tts.minimax_speech(
            "Hi.", "voice_1", str(tmp_path / "a.mp3"), account="first-ok"
        )
    assert post.call_args.kwargs["json"]["account"] == "first-ok"


def test_several_mureka_accounts_name_the_first_one_in_the_list_and_the_speech(tmp_path):
    get_answers = [
        _response(TWO_MUREKA_ACCOUNTS),
        _response({"list": [{"id": 1, "title": "A"}], "more": False}),
    ]
    with patch.object(useapi_audio.requests, "get", side_effect=get_answers) as get:
        assert useapi_tts.get_mureka_voice_catalog(TOKEN) is not None
    assert get.call_args_list[1].args[0].endswith("/speech/voices/?account=111")

    answer = _response({"jobid": "j1", "mp3_url": MUREKA_AUDIO_URL})
    with (
        patch.object(useapi_audio.requests, "post", return_value=answer) as post,
        patch.object(useapi_audio.requests, "get", return_value=_response(chunks=[b"a"])),
    ):
        useapi_tts.mureka_speech("Hi.", "7", str(tmp_path / "a.mp3"), account="111")
    assert post.call_args.kwargs["json"]["account"] == "111"


def test_a_retry_after_is_not_capped_and_a_long_one_gives_up_at_once_with_the_reason():
    assert useapi_audio._retry_after_seconds(
        _response({}, 429, {"Retry-After": "900"}), 30.0
    ) == 900.0
    busy = _response({"error": "monthly allowance used up"}, 429, {"Retry-After": "3600"})
    with patch.object(useapi_audio.requests, "post", return_value=busy) as post:
        with pytest.raises(useapi_audio.UseAPIAudioError, match="busy") as caught:
            useapi_tts.kling_tts("Hi.", "voice_1", "/tmp/unused.mp3")
    post.assert_called_once()
    assert "monthly allowance used up" in str(caught.value)
    useapi_audio.time.sleep.assert_not_called()


def test_a_retry_after_of_exactly_the_limit_is_waited_out_but_one_over_is_not(tmp_path):
    limit = int(useapi_audio.MAX_BUSY_RETRY_SECONDS)
    just_over = _response({"error": "busy"}, 429, {"Retry-After": str(limit + 1)})
    with patch.object(useapi_audio.requests, "post", return_value=just_over) as post:
        with pytest.raises(useapi_audio.UseAPIAudioError, match="busy"):
            useapi_tts.kling_tts("Hi.", "voice_1", str(tmp_path / "a.mp3"))
    post.assert_called_once()
    useapi_audio.time.sleep.assert_not_called()

    answers = [
        _response({"error": "busy"}, 429, {"Retry-After": str(limit)}),
        _response({"resource": KLING_AUDIO_URL, "status_name": "succeed"}),
    ]
    with (
        patch.object(useapi_audio.requests, "post", side_effect=answers) as post,
        patch.object(useapi_audio.requests, "get", return_value=_response(chunks=[b"a"])),
    ):
        useapi_tts.kling_tts("Hi.", "voice_1", str(tmp_path / "b.mp3"))
    assert post.call_count == 2
    assert [call.args[0] for call in useapi_audio.time.sleep.call_args_list] == [float(limit)]


def test_a_read_request_with_a_long_retry_after_gives_up_at_once():
    busy = _response({"error": "monthly allowance used up"}, 429, {"Retry-After": "900"})
    with patch.object(useapi_audio.requests, "get", return_value=busy) as get:
        with pytest.raises(useapi_audio.UseAPIAudioError, match="monthly allowance") as caught:
            useapi_audio.get_json("https://api.useapi.net/v1/x", TOKEN)
    get.assert_called_once()
    assert caught.value.status_code == 429
    useapi_audio.time.sleep.assert_not_called()

    # A short one is still waited out in full, not cut to a smaller number.
    answers = [_response({}, 429, {"Retry-After": "120"}), _response({"ok": True})]
    with patch.object(useapi_audio.requests, "get", side_effect=answers):
        assert useapi_audio.get_json("https://api.useapi.net/v1/x", TOKEN) == {"ok": True}
    assert [call.args[0] for call in useapi_audio.time.sleep.call_args_list] == [120.0]


def test_polling_with_a_long_retry_after_is_unconfirmed_at_once():
    busy = _response({"error": "slow down"}, 429, {"Retry-After": "900"})
    with patch.object(useapi_audio.requests, "get", return_value=busy) as get:
        with pytest.raises(useapi_audio.UseAPIAudioUnconfirmedError) as caught:
            useapi_audio.wait_for_job("https://api.useapi.net/v1/x/jobs/1", TOKEN, "1")
    get.assert_called_once()
    assert caught.value.job_id == "1"
    useapi_audio.time.sleep.assert_not_called()


@pytest.mark.parametrize("status_code", [422, 412, 500])
def test_a_rejected_answer_keeps_the_masked_job_id_of_its_record(status_code):
    record = {"jobid": EMAIL_JOB_ID, "status": "failed", "error": "declined"}
    with pytest.raises(useapi_audio.UseAPIAudioError) as caught:
        useapi_audio.check_submission(_response(record, status_code), TOKEN, "Mureka speech")
    assert caught.value.job_id == useapi_audio.safe_job_id(EMAIL_JOB_ID)
    assert "someone@example.com" not in str(caught.value) + caught.value.job_id

    for body in ({"error": "declined"}, ["not", "a", "record"], None):
        with pytest.raises(useapi_audio.UseAPIAudioError) as caught:
            useapi_audio.check_submission(_response(body, status_code), TOKEN, "Mureka speech")
        assert caught.value.job_id == ""


def test_a_rejected_voice_request_keeps_the_job_id_through_the_provider_call():
    record = {"jobid": EMAIL_JOB_ID, "status": "failed", "error": "declined"}
    with patch.object(useapi_audio.requests, "post", return_value=_response(record, 422)):
        with pytest.raises(useapi_audio.UseAPIAudioError) as caught:
            useapi_tts.vids_speech("Hi.", "Holt", "/tmp/unused.wav")
    assert caught.value.job_id == useapi_audio.safe_job_id(EMAIL_JOB_ID)
