"""Aniwaffle voices: requests, retries, voice catalog and WebUI wiring. No network."""

import datetime
import json
import socket
import ssl
import threading
import wave
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import pytest
import requests
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from loguru import logger
from streamlit.testing.v1 import AppTest
from urllib3.exceptions import MaxRetryError, NewConnectionError, ProxyError, SSLError

from app import __version__
from app.config import config
from app.providers.tts import aniwaffle
from app.services import voice
from app.utils import utils
from webui.features.audio import preview


KEY = "awp_test-only"
VOICE = "aniwaffle:builtin_voice_068:Kohana"
WEBUI_MAIN = Path(__file__).parent.parent.parent / "webui" / "Main.py"
FORMATS = ["pcm_24000", "pcm_48000"]
CATALOG = [
    {"id": "voice_own", "name": "My: voice", "output_formats": FORMATS},
    {"id": "voice_other", "name": "Other supplier", "output_formats": ["pcm_44100"]},
    {"id": "builtin_voice_068", "name": "Kohana", "output_formats": FORMATS},
]


class Response:
    def __init__(self, status=200, body=b"\x00\x01" * 48000, content_type="audio/pcm;rate=48000", **headers):
        self.status_code = status
        self.body = body if isinstance(body, bytes) else json.dumps(body).encode()
        self.headers = {"Content-Type": content_type, **headers}
        self.closed = False

    def iter_content(self, chunk_size):
        yield self.body

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.closed = True


def unsent(proxy=False):
    """The way requests reports a refused connection, directly or at the proxy."""
    cause = NewConnectionError(None, "refused")
    return requests.exceptions.ConnectionError(MaxRetryError(None, "/", ProxyError("", cause) if proxy else cause))


# The answer is lost behind an HTTPS proxy: also a ProxyError, but the text was sent.
CUT_BEHIND_PROXY = requests.exceptions.ProxyError(
    MaxRetryError(None, "/", ProxyError("", ConnectionResetError()))
)
NO_ANSWER = "no complete answer from aniwaffle.com"
CHARGED = "; this part may already have been charged"


def error(status, code, detail="details", retryable=True, **headers):
    body = {"code": code, "detail": detail, "retryable": retryable}
    return Response(status, body, "application/json", **headers)


@pytest.fixture(autouse=True)
def settings(monkeypatch):
    monkeypatch.setattr(config, "aniwaffle", {"api_key": KEY})
    monkeypatch.delenv("ANIWAFFLE_API_KEY", raising=False)


@pytest.fixture
def speak(monkeypatch, tmp_path):
    """Read a text through voice.tts() with the given answers of the API."""
    waits = []
    monkeypatch.setattr(aniwaffle, "time", SimpleNamespace(sleep=waits.append))

    def run(text, *answers, rate=1.0):
        with patch.object(requests, "post", side_effect=answers or None, return_value=Response()) as post:
            try:
                result = voice.tts(text, VOICE, rate, str(tmp_path / "audio.mp3"))
            except RuntimeError as exc:
                result = exc
        assert all(answer.closed for answer in answers[:post.call_count] if isinstance(answer, Response))
        return result, post, waits

    run.output = tmp_path / "audio.mp3"
    return run


def sent(post):
    return [call.kwargs["json"]["text"] for call in post.call_args_list]


def test_request_uses_the_native_api_and_publishes_a_real_mp3(speak):
    result, post, _ = speak("Hello there. How are you?", rate=1.5)
    assert result.subs == ["Hello there", "How are you"]
    assert voice.get_audio_duration(str(speak.output)) == pytest.approx(1.0, abs=0.1)
    call, = post.call_args_list
    assert call.args == ("https://aniwaffle.com/v1/tts",)
    assert call.kwargs["json"] == {
        "text": "Hello there. How are you?", "voice_id": "builtin_voice_068",
        "model": "waffle:0.1-flash-preview", "output_format": "pcm_48000",
    }
    headers = call.kwargs["headers"]
    assert headers["Authorization"] == f"Bearer {KEY}"
    assert headers["X-Aniwaffle-Client"] == f"moneyprinterturbo/{__version__}"
    assert call.kwargs["allow_redirects"] is False


def test_long_script_is_sent_in_parts_and_subtitles_cover_every_sentence(speak, tmp_path):
    text = " ".join(f"This is sentence number {index} of the script." for index in range(40))
    result, post, _ = speak(text)
    assert len(post.call_args_list) > 1
    assert all(len(part) <= 500 for part in sent(post))
    assert " ".join(sent(post)) == text
    keys = [call.kwargs["headers"]["Idempotency-Key"] for call in post.call_args_list]
    assert len(set(keys)) == len(keys)
    voice.create_subtitle(result, text, str(tmp_path / "subtitle.srt"))
    assert (tmp_path / "subtitle.srt").read_text(encoding="utf-8").count("-->") == 40


def test_own_tags_are_kept_and_repeated_at_a_cut_and_other_markup_is_escaped():
    assert aniwaffle._spoken_parts([r"<happy>Hi. [laughing]", r"[music] a < b<br> \[ok</happy> Bye."]) == [
        "<happy>Hi. [laughing]</happy>",
        r"<happy>\[music] a \< b\<br> \[ok</happy> Bye.",
    ]


def test_chosen_model_is_sent(speak):
    config.aniwaffle["model_id"] = "waffle:0.1-preview"
    _, post, _ = speak("Hello.")
    assert post.call_args.kwargs["json"]["model"] == "waffle:0.1-preview"


def test_oversized_answer_is_refused(speak, monkeypatch):
    monkeypatch.setattr(aniwaffle, "_MAX_AUDIO_BYTES", 1000)
    result, _, _ = speak("Hello.")
    assert "ContentDecodingError" in str(result)
    assert not speak.output.exists()


@pytest.mark.parametrize("text", [
    "あ" * 397 + "<happy>はい</happy>",
    "<happy>" + "あ" * 390 + "。</happy>",
    "[laughing] " * 48,
    "word, " * 100,
])
def test_a_sentence_is_never_cut(text):
    assert aniwaffle._split(text) == [text.strip()]


STARTS, WORDS, LONG = "Start here. " * 33, "word " * 85, "word " * 97 + "test."
JAPANESE = "（" + "あ" * 398 + "。"


@pytest.mark.parametrize("text, payloads", [
    (f"{STARTS}\n<happy>\n{WORDS}\n</happy>", [STARTS.strip(), f"<happy>\n{WORDS}\n</happy>"]),
    (f"<happy>\n{WORDS}.\n</happy>\n{STARTS}", [f"<happy>\n{WORDS}.\n</happy>", STARTS.strip()]),
    (f"{STARTS}\n<happy> \n{WORDS}\n</happy>", [STARTS.strip(), f"<happy> \n{WORDS}\n</happy>"]),
    (f"{STARTS}\r\n<happy>\r\n<whispering> \r\n{WORDS}\r\n</whispering></happy>",
     [STARTS.strip(), f"<happy>\r\n<whispering> \r\n{WORDS}\r\n</whispering></happy>"]),
    (f"Hi.\n{LONG}\n<happy> \nWelcome back!\n</happy>", ["Hi.", LONG, "<happy> \nWelcome back!\n</happy>"]),
    (f"{LONG}\n<happy>\n……おかえり！\n</happy>", [LONG, "<happy>\n……おかえり！\n</happy>"]),
    (f"{WORDS}: <happy>\n{WORDS}.</happy>", [f"{WORDS}: <happy></happy>", f"<happy>{WORDS}.</happy>"]),
    (f"<happy> \n{WORDS}\n</happy>", [f"<happy> \n{WORDS}\n</happy>"]),
    (f"<happy>{JAPANESE}）</happy>次へ。", [f"<happy>{JAPANESE}）</happy>", "次へ。"]),
    (f"<happy>{JAPANESE}＊。</happy>次へ。", [f"<happy>{JAPANESE}＊。</happy>", "次へ。"]),
    (f"{WORDS}.\n[laughing]\n{WORDS}.", [f"{WORDS}.", "[laughing]", f"{WORDS}."]),
    (f"……\n{WORDS}", [f"……\n{WORDS}".strip()]),
    ("Hello.\n<happy>", ["Hello.\n<happy></happy>"]),
], ids=["line", "start", "space", "nested lines", "full sentence before", "ellipsis", "end of a line", "space at the start", "bracket", "symbol", "sound", "symbols first", "tag at the end"])
def test_every_part_has_something_to_speak(speak, text, payloads):
    result, post, _ = speak(text)
    assert result.subs
    assert sent(post) == payloads


def test_parts_end_after_the_closing_tags_of_a_sentence():
    line = "<happy>" + "I am so glad you came. " * 16 + "Hello!</happy> "
    assert aniwaffle._split(line + line) == [line.strip()] * 2


@pytest.mark.parametrize("first, wait", [
    (requests.exceptions.ReadTimeout(), 2),
    (error(409, "idempotency_in_progress", **{"Retry-After": "3"}), 3),
    (error(429, "rate_limited", **{"Retry-After": "7"}), 7),
    (error(429, "rate_limited", **{"Retry-After": "60"}), 60),
    (error(503, "provider_unavailable"), 2),
])
def test_every_retry_repeats_the_idempotency_key(speak, first, wait):
    result, post, waits = speak("Hello.", first, Response())
    assert result.subs
    assert waits == [wait]
    first_call, second_call = post.call_args_list
    assert first_call == second_call


@pytest.mark.parametrize("answers, reason", [
    ([error(401, "unauthorized", f"Invalid key {KEY}\n")], "HTTP 401 unauthorized: Invalid key ***"),
    ([error(409, "voice_deleted")], "HTTP 409 voice_deleted: details"),
    ([error(402, "insufficient_credit", "Too low.")], "HTTP 402 insufficient_credit: Too low."),
    ([Response(302, b"")], "HTTP 302 unexpected response"),
    ([Response(200, b"<html>", "text/html")], "HTTP 200 unexpected response" + CHARGED),
    ([error(500, "provider_error"), error(410, "idempotency_result_unavailable")],
     "HTTP 500 provider_error: details" + CHARGED),
    ([error(503, "provider_unavailable")] * 5, "HTTP 503 provider_unavailable: details" + CHARGED),
    ([requests.exceptions.ConnectionError(KEY)] * 5, f"{NO_ANSWER} (ConnectionError)" + CHARGED),
    ([CUT_BEHIND_PROXY] * 5, f"{NO_ANSWER} (ProxyError)" + CHARGED),
    ([requests.exceptions.ReadTimeout(), error(402, "insufficient_credit", "Too low.")],
     "HTTP 402 insufficient_credit: Too low" + CHARGED),
    ([unsent()] * 5, f"{NO_ANSWER} (ConnectionError)"),
    ([unsent(proxy=True)] * 5, f"{NO_ANSWER} (ConnectionError)"),
    ([error(429, "rate_limited", **{"Retry-After": "1"})] * 5, "HTTP 429 rate_limited: details"),
    ([error(429, "rate_limited", "Busy.", **{"Retry-After": "90"})], "HTTP 429 rate_limited: Busy; try again in 90 s"),
    ([error(503, "provider_unavailable", retryable=False)], "HTTP 503 provider_unavailable: details" + CHARGED),
    ([error(503, "organization_account_missing", retryable=False)], "HTTP 503 organization_account_missing: details"),
    ([requests.exceptions.ReadTimeout(), error(503, "organization_account_missing", retryable=False)],
     "HTTP 503 organization_account_missing: details" + CHARGED),
])
def test_failures_stop_with_the_reason_and_keep_the_old_audio(speak, answers, reason):
    speak.output.write_bytes(b"previous")
    result, post, _ = speak("Hello.", *answers)
    assert isinstance(result, RuntimeError)
    assert str(result).strip() == f"Aniwaffle: {reason}"
    assert post.call_count == len(answers)
    assert speak.output.read_bytes() == b"previous"


@pytest.mark.parametrize("target, failure", [
    ("app.providers.tts.aniwaffle.wave.open", {"side_effect": OSError("disk full")}),
    ("app.providers.tts.audio.validate_remote_tts_audio", {"side_effect": ValueError("bad audio")}),
    ("app.providers.tts.useapi._encode_narration", {"return_value": False}),
])
def test_local_failure_does_not_order_the_part_again(speak, target, failure):
    speak.output.write_bytes(b"previous")
    with patch(target, **failure):
        result, post, _ = speak("Hello.")
    assert post.call_count == 1
    assert "could not be saved" in str(result) and str(result).endswith(CHARGED)
    assert speak.output.read_bytes() == b"previous"


@pytest.mark.parametrize("second, reason", [
    (error(402, "insufficient_credit", "Too low."), "HTTP 402 insufficient_credit: Too low"),
    (requests.exceptions.ReadTimeout(), f"{NO_ANSWER} (ReadTimeout)" + CHARGED),
])
def test_failure_of_a_later_part_mentions_the_earlier_ones(speak, second, reason):
    text = "This is one sentence of the script. " * 20
    result, _, _ = speak(text, Response(), *[second] * 5)
    assert str(result) == f"Aniwaffle: {reason}. Earlier parts used credits. Generating again starts from the beginning."


@pytest.fixture
def certificate_error(tmp_path, monkeypatch):
    """What requests raises for a real TLS server with an unknown certificate."""
    key, name = ec.generate_private_key(ec.SECP256R1()), x509.Name([])
    now = datetime.datetime.now(datetime.timezone.utc)
    certificate = (
        x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(key.public_key())
        .serial_number(1).not_valid_before(now - datetime.timedelta(days=1))
        .not_valid_after(now + datetime.timedelta(days=1)).sign(key, hashes.SHA256())
    )
    pem = tmp_path / "server.pem"
    pem.write_bytes(certificate.public_bytes(serialization.Encoding.PEM) + key.private_bytes(
        serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()
    ))
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(pem)
    monkeypatch.delenv("REQUESTS_CA_BUNDLE", raising=False)
    monkeypatch.delenv("CURL_CA_BUNDLE", raising=False)

    def catch(proxy):
        def serve():
            connection = server.accept()[0]
            connection.settimeout(10)
            with connection:
                if proxy == "http":
                    connection.recv(4096)
                    connection.sendall(b"HTTP/1.1 200 OK\r\n\r\n")
                with pytest.raises(ssl.SSLError):
                    context.wrap_socket(connection, server_side=True)

        with socket.create_server(("127.0.0.1", 0)) as server:
            address = f"127.0.0.1:{server.getsockname()[1]}"
            thread = threading.Thread(target=serve, daemon=True)
            thread.start()
            url = "https://aniwaffle.invalid" if proxy else f"https://{address}"
            with requests.Session() as session, pytest.raises(requests.exceptions.ConnectionError) as error:
                session.trust_env = False
                session.post(url, timeout=10, proxies={"https": f"{proxy}://{address}"} if proxy else {})
            thread.join(10)
        return error.value

    return catch


@pytest.mark.parametrize("proxy, peer", [("", "aniwaffle.com"), ("http", "aniwaffle.com"), ("https", "the proxy")])
def test_unknown_certificate_stops_without_a_charge_warning(speak, certificate_error, proxy, peer):
    failure = certificate_error(proxy)
    result, post, _ = speak("Hello.", failure)
    assert str(result) == f"Aniwaffle: the certificate of {peer} could not be verified"
    assert post.call_count == 1

    result, post, _ = speak("Hello.", requests.exceptions.ReadTimeout(), failure)
    assert str(result) == f"Aniwaffle: the certificate of {peer} could not be verified" + CHARGED
    assert post.call_count == 2


def test_other_tls_errors_keep_the_charge_warning(speak):
    failure = requests.exceptions.SSLError(MaxRetryError(None, "/", SSLError(ssl.SSLEOFError("cut"))))
    result, post, _ = speak("Hello.", *[failure] * 5)
    assert str(result) == f"Aniwaffle: {NO_ANSWER} (SSLError)" + CHARGED
    assert post.call_count == 5


@pytest.mark.parametrize("position", ["left:near", "left:far", "right:near", "right:far", "center"])
def test_position_and_whisper_are_reopened_at_a_cut(position):
    line = "quiet " * 50 + "now."
    span = f"<{position}><whispering>{line}</whispering></{position}>"
    text = f"<{position}><whispering>{line} {line}</whispering></{position}>"
    assert aniwaffle._spoken_parts(aniwaffle._split(text)) == [span, span]
    assert aniwaffle._split(f"{span} {span}") == [span, span]


@pytest.mark.parametrize("channels", [1, 2])
def test_join_preserves_channels_and_frame_count(tmp_path, channels):
    output = str(tmp_path / "joined.wav")
    model = "waffle:0.1-stereo-preview" if channels == 2 else "waffle:0.1-flash-preview"
    config.aniwaffle["model_id"] = model
    frames = [b"\x00\x20\x00\x00", b"\x00\x00\x00\x20"] if channels == 2 else [b"\x00\x20", b"\x00\x10"]
    answers = [Response(body=frame * 48000, **{"X-Audio-Channels": str(channels)}) for frame in frames]
    with patch.object(requests, "post", side_effect=answers) as post:
        result = voice.tts(f"{WORDS}.\n{WORDS}.", VOICE, 1.0, output)
    assert result.subs
    assert [call.kwargs["json"]["model"] for call in post.call_args_list] == [model, model]
    with wave.open(output, "rb") as joined:
        assert joined.getnchannels() == channels
        assert joined.getframerate() == 24000
        assert joined.getnframes() == 48000
        for frame in frames:
            assert joined.readframes(24000) == frame * 24000


@pytest.mark.parametrize("answer", [Response(), Response(body=b"ab", **{"X-Audio-Channels": "2"})])
def test_stereo_refuses_mono_or_incomplete_frames_without_retry(speak, answer):
    config.aniwaffle["model_id"] = "waffle:0.1-stereo-preview"
    result, post, _ = speak("Hello.", answer)
    assert "invalid 2-channel PCM response" + CHARGED in str(result)
    post.assert_called_once()
    assert not speak.output.exists()


@pytest.mark.parametrize("model", ["waffle:0.1-flash-preview", "waffle:0.1-preview"])
@pytest.mark.parametrize("position", ["left:near", "left:far", "right:near", "right:far", "center"])
def test_mono_rejects_late_positions_before_spending_but_accepts_literals(speak, model, position):
    config.aniwaffle["model_id"] = model
    first = "The small boats came back home. " * 12
    tagged = f"<{position}>Can you hear me now?</{position}>"
    assert aniwaffle._split(first + tagged) == [first.strip(), tagged]
    result, post, _ = speak(first + tagged)
    assert str(result) == "Aniwaffle: select Waffle Stereo to use position tags"
    post.assert_not_called()
    assert not speak.output.exists()

    literal = tagged.replace("<", r"\<")
    result, post, _ = speak(literal)
    assert result.subs
    assert sent(post) == [literal]
    assert post.call_args.kwargs["json"]["model"] == model


def test_unknown_model_is_refused_before_a_request(speak):
    config.aniwaffle["model_id"] = "waffle:unknown"
    result, post, _ = speak("Hello.")
    assert "model_id must be one of" in str(result)
    post.assert_not_called()


def test_traceback_of_a_failure_does_not_contain_the_key(speak):
    # Loguru prints the values of the variables in every traceback line.
    messages = []
    handler = logger.add(messages.append, diagnose=True, backtrace=True)
    try:
        result, _, _ = speak("Hello.", *[requests.exceptions.ConnectionError()] * 5)
        logger.opt(exception=result).error("failed")
    finally:
        logger.remove(handler)
    assert "RuntimeError" in "".join(messages)
    assert KEY not in "".join(messages)


@pytest.mark.parametrize("key", ["", "awp two words", "awp_ключ"])
def test_unusable_key_is_refused_before_a_request(speak, key):
    config.aniwaffle["api_key"] = key
    result, post, _ = speak("Hello.")
    assert "API key" in str(result) and "two words" not in str(result)
    post.assert_not_called()
    with patch.object(requests, "get") as get:
        assert aniwaffle.get_aniwaffle_voices(key) is None
    get.assert_not_called()


def test_catalog_lists_usable_voices_with_the_default_first():
    answer = Response(200, {"voices": CATALOG}, "application/json")
    with patch.object(requests, "get", return_value=answer) as get:
        assert aniwaffle.get_aniwaffle_voices(KEY) == [VOICE, "aniwaffle:voice_own:My: voice"]
    assert get.call_args.args == ("https://aniwaffle.com/v1/voices",)
    assert get.call_args.kwargs["headers"] == {
        "Authorization": f"Bearer {KEY}", "X-Aniwaffle-Client": f"moneyprinterturbo/{__version__}",
    }
    assert get.call_args.kwargs["allow_redirects"] is False and answer.closed
    with patch.object(requests, "get", return_value=Response(200, {"voices": []}, "application/json")):
        assert aniwaffle.get_aniwaffle_voices(KEY) == []


@pytest.mark.parametrize("answer", [
    error(401, "unauthorized"), Response(200, b"[]"), Response(200, {"voices": [{"id": "x"}]}),
    requests.exceptions.ConnectionError(),
])
def test_failed_catalog_is_not_an_empty_catalog(answer):
    with patch.object(requests, "get", side_effect=[answer]):
        assert aniwaffle.get_aniwaffle_voices(KEY) is None


@pytest.fixture
def page(monkeypatch):
    """Run the WebUI with Aniwaffle selected; returns the app and its UI settings."""
    def run(voices, saved=""):
        ui = {**config.ui, "voice_mode": "tts", "tts_server": "aniwaffle", "voice_name": saved}
        monkeypatch.setattr(config, "ui", ui)
        monkeypatch.setattr(config, "try_save_config", lambda: True)
        monkeypatch.setattr(aniwaffle, "get_aniwaffle_voices", lambda key: voices)
        app = AppTest.from_file(str(WEBUI_MAIN), default_timeout=30)
        app.session_state["ui_language"] = "en"
        app.session_state["voice_picker_native"] = True
        app.run()
        assert not app.exception
        return app, ui
    return run


@pytest.mark.parametrize("voices, saved, selected", [
    ([VOICE, "aniwaffle:v2:Two"], "", VOICE),
    ([VOICE, "aniwaffle:v2:New name"], "aniwaffle:v2:Two", "aniwaffle:v2:New name"),
    ([VOICE, "aniwaffle:v2:Two"], "aniwaffle:v2", "aniwaffle:v2:Two"),
    (None, "aniwaffle:v2:Two", "aniwaffle:v2:Two"),
])
def test_page_selects_the_default_and_keeps_a_saved_voice(page, voices, saved, selected):
    app, ui = page(voices, saved)
    assert ui["voice_name"] == selected
    assert any("Aniwaffle voices could not be loaded" in item.value for item in app.warning) == (voices is None)
    boxes = {str(item.key): item for item in app.selectbox}
    picker = next(boxes[key] for key in boxes if key.startswith("speech_synthesis_select_aniwaffle"))
    assert picker.value == selected and len(picker.options) == len(voices or [saved])
    assert next(boxes[key] for key in boxes if key.startswith("voice_rate_select")).disabled


@pytest.mark.parametrize("field, value", [("api_key", "awp_new"), ("model_id", "waffle:0.1-preview")])
def test_changed_settings_invalidate_the_preview(field, value):
    before = preview.get_voice_preview_provider_signature("aniwaffle")
    config.aniwaffle[field] = value
    after = preview.get_voice_preview_provider_signature("aniwaffle")
    assert before != after
    assert "awp_" not in f"{before}{after}"


def test_sample_is_english_on_a_page_in_another_language():
    locales = utils.load_locales(utils.root_dir() + "/webui/i18n")
    sample = preview.get_voice_preview_sample(VOICE, locales=locales, tr=lambda key: "示例")
    assert sample == "This is an example text for testing speech synthesis"
