"""useapi.net voices inside MPT's voice pipeline: dispatch, splitting, joining
and subtitle timing.  The useapi.net client and FFmpeg work are mocked."""

import os
from contextlib import ExitStack
from unittest.mock import patch

import pytest

from app.config import config
from app.providers.tts import audio as tts_audio
from app.providers.tts import useapi as useapi_tts
from app.providers.tts.voices import parse_voice_name
from app.services import useapi_audio, voice


class _Clip:
    """Minimal AudioFileClip: durations by file name, usable as a context manager."""

    durations = {}

    def __init__(self, path):
        self.duration = self.durations.get(os.path.basename(path), 1.0)

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return False


@pytest.fixture
def pipeline(tmp_path):
    """Mock the decode checks and joins; record the synthesized chunks."""
    calls = {
        "chunks": [], "concat": None, "encode": None,
        "accounts": {"acc-1": {"account": "acc-1"}}, "account_reads": [],
    }

    def read_accounts(url, api_token, *args, **kwargs):
        calls["account_reads"].append(url)
        return calls["accounts"]

    def concat(files, output, *, channels):
        assert channels == 1
        calls["concat"] = list(files)
        with open(output, "wb") as handle:
            handle.write(b"joined")
        return True

    def encode(source, output):
        calls["encode"] = (source, output)
        with open(output, "wb") as handle:
            handle.write(b"encoded")
        return True

    _Clip.durations = {}
    with ExitStack() as stack:
        stack.enter_context(patch.object(useapi_tts, "AudioFileClip", _Clip))
        stack.enter_context(patch.object(tts_audio, "validate_remote_tts_audio"))
        stack.enter_context(patch.object(voice, "_concat_audio_files", side_effect=concat))
        stack.enter_context(patch.object(useapi_tts, "_encode_narration", side_effect=encode))
        # The account list is the only read a narration makes before its speech
        # requests; the speech calls themselves are mocked per test.
        stack.enter_context(patch.object(useapi_audio, "require_api_key", return_value="token"))
        stack.enter_context(patch.object(useapi_audio, "get_json", side_effect=read_accounts))
        yield calls


def _fake_synth(calls, data=b"audio"):
    def synth(text, *args, **kwargs):
        output = args[-1]
        calls["chunks"].append(text)
        with open(output, "wb") as handle:
            handle.write(data)
    return synth


def test_voice_identities_are_recognized_and_parsed():
    kling = "useapi-kling:voice_1:Narrator"
    vids = "useapi-vids:Holt-Informative"
    assert voice.infer_tts_provider(kling) == "useapi-kling"
    assert useapi_tts.parse_kling_speaker_id(kling) == "voice_1"
    assert useapi_tts.parse_kling_speaker_id("useapi-kling:voice_2") == "voice_2"
    assert useapi_tts.parse_kling_speaker_id("useapi-kling:a-Male:B: C") == "a-Male"
    assert voice.infer_tts_provider(vids) == "useapi-vids"
    assert useapi_tts.parse_vids_voice_name(vids) == "Holt"
    assert useapi_tts.parse_vids_voice_name("useapi-vids:nyla") == "Nyla"
    # Google's own voice id names the same voice.
    assert useapi_tts.parse_vids_voice_name("useapi-vids:Charon") == "Holt"
    minimax = "useapi-minimax:voice_1:Deep Storyteller (English)-Male"
    mureka = "useapi-mureka:12345:Sarah (en)"
    assert voice.infer_tts_provider(minimax) == "useapi-minimax"
    assert voice.infer_tts_provider(mureka) == "useapi-mureka"
    assert useapi_tts.parse_minimax_voice_id(minimax) == "voice_1"
    assert useapi_tts.parse_minimax_voice_id("useapi-minimax:voice_2") == "voice_2"
    assert useapi_tts.parse_mureka_voice_id(mureka) == "12345"
    # The direct MiniMax developer-API voices are a different service.
    assert voice.infer_tts_provider("minimax:voice_1") == "minimax-tts"
    assert useapi_tts.parse_minimax_voice_id("minimax:voice_1") == ""
    for name in (kling, vids, minimax, mureka):
        assert not voice.is_azure_v1_voice(name)
        assert parse_voice_name(name) == name
    for name in (None, "", "kokoro:af_heart", "useapi-kling:"):
        assert useapi_tts.parse_kling_speaker_id(name) == ""
        assert useapi_tts.parse_vids_voice_name(name) == ""
        assert useapi_tts.parse_minimax_voice_id(name) == ""
        assert useapi_tts.parse_mureka_voice_id(name) == ""


def test_vids_voice_list_is_local_and_complete():
    voices = useapi_tts.get_vids_voices()
    assert len(voices) == 30
    assert voices[0] == "useapi-vids:Nyla-Soft"
    assert "useapi-vids:Holt-Informative" in voices


def test_kling_voice_reads_the_script_in_one_request(tmp_path, pipeline):
    output = tmp_path / "audio.mp3"
    _Clip.durations = {"chunk_0.mp3": 4.0, "narration.mp3": 4.0}
    with patch.object(
        useapi_tts, "kling_tts", side_effect=_fake_synth(pipeline)
    ) as kling:
        sub_maker = voice.tts(
            "Hello there. How are you?", "useapi-kling:voice_1:Narrator", 1.2, str(output)
        )

    assert sub_maker is not None
    assert output.read_bytes() == b"audio"
    assert pipeline["chunks"] == ["Hello there. How are you?"]
    assert kling.call_args.args[1] == "voice_1"
    assert kling.call_args.kwargs == {"speed": 1.2, "emotion": ""}
    assert pipeline["concat"] is None and pipeline["encode"] is None
    assert sub_maker.subs == ["Hello there", "How are you"]
    assert sub_maker.offset[-1][1] == 40_000_000
    assert voice.get_audio_duration(sub_maker) == pytest.approx(4.0)


def test_kling_voice_passes_the_configured_emotion(tmp_path, pipeline):
    with (
        patch.dict(config.app, {"useapi_kling_tts_emotion": "happy"}),
        patch.object(useapi_tts, "kling_tts", side_effect=_fake_synth(pipeline)) as kling,
    ):
        voice.tts("Hi.", "useapi-kling:voice_1", 1.0, str(tmp_path / "a.mp3"))
    assert kling.call_args.kwargs["emotion"] == "happy"


def test_a_long_kling_script_is_split_at_sentences_and_joined_in_order(
    tmp_path, pipeline
):
    sentence = "This sentence is read aloud by the narrator. "
    text = (sentence * 400).strip()
    output = tmp_path / "audio.mp3"
    with patch.object(useapi_tts, "kling_tts", side_effect=_fake_synth(pipeline)):
        sub_maker = voice.tts(text, "useapi-kling:voice_1", 1.0, str(output))

    chunks = pipeline["chunks"]
    assert len(chunks) > 1
    assert all(chunk.endswith(".") for chunk in chunks)
    assert " ".join(chunks) == text
    assert all(
        voice.estimate_no_voice_duration(chunk)
        <= useapi_tts.KLING_TTS_CHUNK_SECONDS
        for chunk in chunks
    )
    assert [os.path.basename(path) for path in pipeline["concat"]] == [
        f"chunk_{index}.mp3" for index in range(len(chunks))
    ]
    assert output.read_bytes() == b"joined"
    assert len(sub_maker.subs) == 400
    # Offsets run on across the joins without going backwards.
    ends = [end for _start, end in sub_maker.offset]
    assert ends == sorted(ends)


def test_an_unsupported_kling_speed_is_reported_and_kept_in_range(tmp_path, pipeline):
    with (
        patch.object(useapi_tts, "kling_tts", side_effect=_fake_synth(pipeline)) as kling,
        patch.object(voice.logger, "warning") as warning,
    ):
        voice.tts("Hi.", "useapi-kling:voice_1", 3.0, str(tmp_path / "a.mp3"))
    assert kling.call_args.kwargs["speed"] == 2.0
    assert any("0.8 to 2.0" in str(call.args[0]) for call in warning.call_args_list)


def test_undecodable_audio_never_replaces_a_good_narration(tmp_path, pipeline):
    output = tmp_path / "audio.mp3"
    output.write_bytes(b"previous")
    with (
        patch.object(useapi_tts, "kling_tts", side_effect=_fake_synth(pipeline)) as kling,
        patch.object(
            tts_audio, "validate_remote_tts_audio", side_effect=ValueError("not audio")
        ),
    ):
        assert voice.tts("Hi.", "useapi-kling:voice_1", 1.0, str(output)) is None
    # The accepted request is not repeated to repair a bad file.
    kling.assert_called_once()
    assert output.read_bytes() == b"previous"
    assert [path.name for path in tmp_path.iterdir()] == ["audio.mp3"]


def test_slower_kling_speed_makes_smaller_chunks(tmp_path, pipeline):
    text = ("A short sentence for timing. " * 300).strip()
    with patch.object(useapi_tts, "kling_tts", side_effect=_fake_synth(pipeline)):
        voice.tts(text, "useapi-kling:voice_1", 2.0, str(tmp_path / "fast.mp3"))
    fast = len(pipeline["chunks"])
    pipeline["chunks"].clear()
    with patch.object(useapi_tts, "kling_tts", side_effect=_fake_synth(pipeline)):
        voice.tts(text, "useapi-kling:voice_1", 0.8, str(tmp_path / "slow.mp3"))
    assert len(pipeline["chunks"]) > fast


def test_vids_voice_converts_its_wav_and_ignores_speed(tmp_path, pipeline):
    output = tmp_path / "audio.mp3"
    with (
        patch.object(useapi_tts, "vids_speech", side_effect=_fake_synth(pipeline)) as vids,
        patch.object(voice.logger, "warning") as warning,
    ):
        sub_maker = voice.tts("Welcome back.", "useapi-vids:Holt-Informative", 1.5, str(output))

    assert sub_maker is not None
    assert vids.call_args.args[1] == "Holt"
    # One WAV chunk is re-encoded into the MP3 the pipeline asked for.
    assert pipeline["encode"][0].endswith("chunk_0.wav")
    assert output.read_bytes() == b"encoded"
    assert any("Google Vids speech" in str(call.args[0]) for call in warning.call_args_list)


def test_a_vids_script_over_the_request_limit_uses_as_few_requests_as_possible(
    tmp_path, pipeline
):
    text = ("Every sentence here has the same length to keep it simple. " * 90).strip()
    assert len(text) > 2 * useapi_tts.VIDS_SPEECH_MAX_CHARS
    with patch.object(useapi_tts, "vids_speech", side_effect=_fake_synth(pipeline)):
        voice.tts(text, "useapi-vids:Kaci-Bright", 1.0, str(tmp_path / "a.mp3"))
    chunks = pipeline["chunks"]
    assert len(chunks) == 3
    assert all(len(chunk) <= useapi_tts.VIDS_SPEECH_MAX_CHARS for chunk in chunks)
    assert " ".join(chunks) == text


def test_a_failed_request_returns_none_and_leaves_no_partial_output(tmp_path, pipeline):
    output = tmp_path / "audio.mp3"
    calls = {"count": 0}

    def fail_second(text, speaker, path, **kwargs):
        calls["count"] += 1
        if calls["count"] == 2:
            raise useapi_audio.UseAPIAudioError("Kling refused the text")
        with open(path, "wb") as handle:
            handle.write(b"audio")

    text = ("This sentence is read aloud by the narrator. " * 400).strip()
    with patch.object(useapi_tts, "kling_tts", side_effect=fail_second):
        assert voice.tts(text, "useapi-kling:voice_1", 1.0, str(output)) is None
    assert calls["count"] == 2
    assert not output.exists()
    assert not [p for p in tmp_path.iterdir() if p.name.startswith(".useapi-tts-")]


def test_invalid_voice_names_fail_without_a_request(tmp_path):
    with (
        patch.object(useapi_tts, "kling_tts") as kling,
        patch.object(useapi_tts, "vids_speech") as vids,
        patch.object(useapi_tts, "minimax_speech") as minimax,
        patch.object(useapi_tts, "mureka_speech") as mureka,
    ):
        assert voice.tts("Hi.", "useapi-kling:", 1.0, str(tmp_path / "a.mp3")) is None
        assert voice.tts("Hi.", "useapi-vids:", 1.0, str(tmp_path / "b.mp3")) is None
        assert voice.tts("Hi.", "useapi-minimax:", 1.0, str(tmp_path / "c.mp3")) is None
        assert voice.tts("Hi.", "useapi-mureka:", 1.0, str(tmp_path / "d.mp3")) is None
        # A Mureka voice is a number; anything else is not sent.
        assert voice.tts("Hi.", "useapi-mureka:abc:X", 1.0, str(tmp_path / "e.mp3")) is None
    for service in (kling, vids, minimax, mureka):
        service.assert_not_called()


def test_voice_errors_are_logged_without_the_account_email(tmp_path, pipeline):
    messages = []
    sink = voice.logger.add(messages.append, level="DEBUG")
    try:
        with patch.object(
            useapi_tts,
            "vids_speech",
            side_effect=useapi_audio.UseAPIAudioError(
                "job failed: id=j1-u1-email:someone@example.com-bot:google-vids",
                job_id="j1-u1-email:someone@example.com-bot:google-vids",
            ),
        ):
            assert voice.tts("Hi.", "useapi-vids:Holt", 1.0, str(tmp_path / "a.mp3")) is None
    finally:
        voice.logger.remove(sink)
    logged = "".join(map(str, messages))
    assert "email:***" in logged
    assert "someone" not in logged


def test_minimax_voice_reads_the_script_with_the_voice_id_and_speed(tmp_path, pipeline):
    output = tmp_path / "audio.mp3"
    _Clip.durations = {"chunk_0.mp3": 4.0, "narration.mp3": 4.0}
    with patch.object(
        useapi_tts, "minimax_speech", side_effect=_fake_synth(pipeline)
    ) as minimax:
        sub_maker = voice.tts(
            "Hello there. How are you?",
            "useapi-minimax:voice_1:Deep Storyteller (English)-Male", 1.4, str(output),
        )

    assert sub_maker is not None
    assert output.read_bytes() == b"audio"
    assert pipeline["chunks"] == ["Hello there. How are you?"]
    assert minimax.call_args.args[1] == "voice_1"
    assert minimax.call_args.kwargs == {"speed": 1.4, "account": "acc-1"}
    assert pipeline["concat"] is None and pipeline["encode"] is None
    assert sub_maker.subs == ["Hello there", "How are you"]
    assert sub_maker.offset[-1][1] == 40_000_000


def test_minimax_speed_outside_its_range_is_reported_and_kept_in_range(tmp_path, pipeline):
    with (
        patch.object(useapi_tts, "minimax_speech", side_effect=_fake_synth(pipeline)) as minimax,
        patch.object(voice.logger, "warning") as warning,
    ):
        voice.tts("Hi.", "useapi-minimax:voice_1", 0.3, str(tmp_path / "a.mp3"))
    assert minimax.call_args.kwargs["speed"] == 0.5
    assert any("0.5 to 2.0" in str(call.args[0]) for call in warning.call_args_list)


def test_a_long_minimax_script_is_split_at_sentences_and_joined_in_order(tmp_path, pipeline):
    text = ("Every sentence here has the same length to keep it simple. " * 150).strip()
    assert len(text) > 2 * useapi_tts.MINIMAX_SPEECH_MAX_CHARS
    output = tmp_path / "audio.mp3"
    with patch.object(useapi_tts, "minimax_speech", side_effect=_fake_synth(pipeline)):
        sub_maker = voice.tts(text, "useapi-minimax:voice_1", 1.0, str(output))
    chunks = pipeline["chunks"]
    assert len(chunks) == 3
    assert all(len(chunk) <= useapi_tts.MINIMAX_SPEECH_MAX_CHARS for chunk in chunks)
    assert all(chunk.endswith(".") for chunk in chunks)
    assert " ".join(chunks) == text
    assert [os.path.basename(path) for path in pipeline["concat"]] == [
        "chunk_0.mp3", "chunk_1.mp3", "chunk_2.mp3",
    ]
    assert output.read_bytes() == b"joined"
    assert len(sub_maker.subs) == 150
    ends = [end for _start, end in sub_maker.offset]
    assert ends == sorted(ends)


def test_mureka_voice_sends_its_numeric_id_and_ignores_speed(tmp_path, pipeline):
    output = tmp_path / "audio.mp3"
    with (
        patch.object(useapi_tts, "mureka_speech", side_effect=_fake_synth(pipeline)) as mureka,
        patch.object(voice.logger, "warning") as warning,
    ):
        sub_maker = voice.tts("Welcome back.", "useapi-mureka:12345:Sarah (en)", 1.5, str(output))
    assert sub_maker is not None
    assert mureka.call_args.args[1] == "12345"
    assert output.read_bytes() == b"audio"
    assert pipeline["encode"] is None
    assert any("Mureka speech" in str(call.args[0]) for call in warning.call_args_list)


def test_a_long_mureka_script_uses_as_few_requests_as_possible(tmp_path, pipeline):
    text = ("Every sentence here has the same length to keep it simple. " * 200).strip()
    assert len(text) > 2 * useapi_tts.MUREKA_SPEECH_MAX_CHARS
    with patch.object(useapi_tts, "mureka_speech", side_effect=_fake_synth(pipeline)):
        voice.tts(text, "useapi-mureka:12345", 1.0, str(tmp_path / "a.mp3"))
    chunks = pipeline["chunks"]
    assert len(chunks) == 3
    assert all(len(chunk) <= useapi_tts.MUREKA_SPEECH_MAX_CHARS for chunk in chunks)
    assert " ".join(chunks) == text


@pytest.mark.parametrize("target,voice_name,accounts_url", [
    ("minimax_speech", "useapi-minimax:voice_1", "https://api.useapi.net/v1/minimax/accounts"),
    ("mureka_speech", "useapi-mureka:12345", "https://api.useapi.net/v1/mureka/accounts"),
])
def test_several_accounts_one_working_account_serves_every_part(
    tmp_path, pipeline, target, voice_name, accounts_url
):
    pipeline["accounts"] = {
        "broken": {"account": "broken", "error": "re-link the account"},
        "no-audio": {"account": "no-audio", "supportAudio": False},
        "first-ok": {"account": "first-ok", "supportAudio": True},
        "second-ok": {"account": "second-ok"},
    }
    if target == "mureka_speech":
        # Mureka accounts have no audio flag; the first one without an error wins.
        expected = "no-audio"
    else:
        expected = "first-ok"
    text = ("Every sentence here has the same length to keep it simple. " * 200).strip()
    with patch.object(useapi_tts, target, side_effect=_fake_synth(pipeline)) as service:
        assert voice.tts(text, voice_name, 1.0, str(tmp_path / "a.mp3")) is not None
    assert service.call_count >= 2
    assert {call.kwargs["account"] for call in service.call_args_list} == {expected}
    # The list is read once for the whole narration.
    assert pipeline["account_reads"] == [accounts_url]


@pytest.mark.parametrize("target,voice_name", [
    ("minimax_speech", "useapi-minimax:voice_1"),
    ("mureka_speech", "useapi-mureka:12345"),
])
def test_no_working_account_stops_a_narration_before_any_speech_request(
    tmp_path, pipeline, target, voice_name
):
    pipeline["accounts"] = {"broken": {"account": "broken", "error": "re-link the account"}}
    messages = []
    sink = voice.logger.add(messages.append, level="DEBUG")
    try:
        with patch.object(useapi_tts, target) as service:
            assert voice.tts("Hi.", voice_name, 1.0, str(tmp_path / "a.mp3")) is None
    finally:
        voice.logger.remove(sink)
    service.assert_not_called()
    assert "No working" in "".join(map(str, messages))


@pytest.mark.parametrize("target,voice_name", [
    ("minimax_speech", "useapi-minimax:voice_1"),
    ("mureka_speech", "useapi-mureka:12345"),
])
def test_a_failed_or_undecodable_part_never_replaces_a_good_narration(
    tmp_path, pipeline, target, voice_name
):
    output = tmp_path / "audio.mp3"
    output.write_bytes(b"previous")
    text = ("This sentence is read aloud by the narrator. " * 200).strip()
    calls = {"count": 0}

    def fail_second(chunk, *args, **kwargs):
        calls["count"] += 1
        if calls["count"] == 2:
            raise useapi_audio.UseAPIAudioUnconfirmedError("may already have been accepted")
        with open(args[-1], "wb") as handle:
            handle.write(b"audio")

    with patch.object(useapi_tts, target, side_effect=fail_second):
        assert voice.tts(text, voice_name, 1.0, str(output)) is None
    # The part that may have been accepted is not sent again.
    assert calls["count"] == 2
    assert output.read_bytes() == b"previous"
    assert [path.name for path in tmp_path.iterdir()] == ["audio.mp3"]

    with (
        patch.object(useapi_tts, target, side_effect=_fake_synth(pipeline)) as service,
        patch.object(tts_audio, "validate_remote_tts_audio", side_effect=ValueError("not audio")),
    ):
        assert voice.tts("Hi.", voice_name, 1.0, str(output)) is None
    service.assert_called_once()
    assert output.read_bytes() == b"previous"
