"""Aniwaffle speech synthesis and voice catalog (https://aniwaffle.com/docs/api-tts)."""

import json
import os
import re
import ssl
import time
import wave
from typing import Union
from uuid import uuid4

import requests
from edge_tts import SubMaker
from loguru import logger
from urllib3.exceptions import ConnectTimeoutError, ProxyError

from app import __version__
from app.config import config
from app.providers.tts import audio as tts_audio
from app.providers.tts.registry import ANIWAFFLE_STEREO_MODEL, TTS_PROVIDERS, resolve_fallback_credential
from app.providers.tts.useapi import _chunked_tts, _pieces
from app.utils.request_logging import trace_http_call


_API_URL = "https://aniwaffle.com/v1"
_DEFAULT_VOICE_ID = "builtin_voice_068"
# The free plan accepts 500 characters per request, including tags repeated at a cut.
_MAX_PART_CHARS = 400
_MAX_ATTEMPTS = 5
_MAX_WAIT_SECONDS = 60
_MAX_AUDIO_BYTES = 50 * 1024 * 1024
_SAMPLE_RATE = 48000
_CHARGED = "this part may already have been charged"
_EARLIER = "Earlier parts used credits. Generating again starts from the beginning."

# Voice tags and characters the user escaped are sent as written. Any other "[", "<"
# or "\" is spoken text, which the API wants escaped.
_SPANS = "happy|sad|angry|afraid|disgusted|surprised|embarrassed|aroused|whispering|shouting"
_SPANS += "|center|(?:left|right):(?:near|far)"
_SOUNDS = "sighing|gasping|panting|sniffing|laughing|groaning|crying|coughing|licking"
_MARKUP = re.compile(rf"(\\[\[<\\]|</?(?:{_SPANS})>|\[(?:{_SOUNDS})\])|[\[<\\]")
# A sentence keeps its closing quotes and tags. An ASCII mark needs a space or the end after it.
_CLOSERS = r"(?:[\"'”’」』)\]）】〉》]|\s*</[a-z:]+>)*"
_SENTENCE_END = re.compile(
    rf"(?:[.!?;]+(?={_CLOSERS}(?:\s|$))|[。！？；…]+){_CLOSERS}\s*|\n+(?:\s*</[a-z:]+>)*\s*"
)
_OPENING_TAG = re.compile(rf"\s*<(?:{_SPANS})>")
# HTTP libraries quote a malformed header value in their errors.
_USABLE_KEY = re.compile(r"[!-~]+")


def get_aniwaffle_api_key() -> str:
    return resolve_fallback_credential("aniwaffle", {"aniwaffle": config.aniwaffle}, os.environ)


def _request(method, path, api_key, *, headers=None, timeout, **kwargs):
    """Return status, headers and the size-limited body; never follow a redirect."""
    with trace_http_call(
        method, getattr(requests, method.lower()), f"{_API_URL}{path}",
        headers={
            "Authorization": f"Bearer {api_key}",
            "X-Aniwaffle-Client": f"moneyprinterturbo/{__version__}",
            **(headers or {}),
        },
        timeout=timeout, allow_redirects=False, stream=True, **kwargs,
    ) as response:
        body = bytearray()
        for chunk in response.iter_content(chunk_size=64 * 1024):
            body.extend(chunk)
            if len(body) > _MAX_AUDIO_BYTES:
                raise requests.exceptions.ContentDecodingError("response is too large")
        return response.status_code, response.headers, bytes(body)


def _error_reason(status: int, body: bytes, api_key: str) -> tuple[str, bool]:
    """The API's explanation in one short line without the key, and whether it is final."""
    try:
        error = json.loads(body)
        reason, final = f"{error['code']}: {error['detail']}", error.get("retryable") is False
    except (ValueError, KeyError, TypeError):
        reason, final = "unexpected response", False
    reason = "".join(char if char.isprintable() else " " for char in reason)
    return f"HTTP {status} {reason.replace(api_key, '***')[:300]}", final


def aniwaffle_voice_id(voice_name: str | None) -> str:
    """The voice ID in ``aniwaffle:<voice_id>[:<name>]``."""
    if not isinstance(voice_name, str) or not voice_name.startswith("aniwaffle:"):
        return ""
    return voice_name.split(":", 2)[1].strip()


def get_aniwaffle_voices(api_key: str) -> list[str] | None:
    """Return the workspace's complete catalog, or None on failure."""
    if not _USABLE_KEY.fullmatch(api_key):
        return None
    try:
        status, _, body = _request("GET", "/voices", api_key, timeout=(5, 10))
        if status != 200:
            logger.warning(f"Aniwaffle voice list failed: {_error_reason(status, body, api_key)[0]}")
            return None
        voices = [
            (voice["id"], voice["name"])
            for voice in json.loads(body)["voices"]
            # Voices of other suppliers do not work with the models offered here.
            if {"pcm_24000", "pcm_48000"} <= set(voice["output_formats"])
        ]
    except (requests.RequestException, ValueError, KeyError, TypeError) as exc:
        logger.warning(f"Aniwaffle voice list failed ({type(exc).__name__})")
        return None
    voices.sort(key=lambda voice: voice[0] != _DEFAULT_VOICE_ID)
    return [f"aniwaffle:{voice_id}:{name}" for voice_id, name in voices]


def _is_spoken(text: str) -> bool:
    return bool(re.search(r"\w", re.sub(rf"</?(?:{_SPANS})>", "", text)))


def _split(text: str) -> list[str]:
    """Few parts that end at sentence ends, each with something to speak. A longer sentence stays whole."""
    chunks, opening = [""], ""
    for sentence in _pieces(text.strip(), _SENTENCE_END):
        # An opening tag on a line of its own belongs to the words after it.
        sentence, opening = opening + sentence, ""
        if _OPENING_TAG.match(sentence) and not _is_spoken(sentence):
            opening = sentence
            continue
        too_long = len(_escape((chunks[-1] + sentence).strip())) > _MAX_PART_CHARS
        if too_long and _is_spoken(chunks[-1]) and _is_spoken(sentence):
            chunks.append("")
        chunks[-1] += sentence
    chunks[-1] += opening
    return [chunk.strip() for chunk in chunks if chunk.strip()]


def _spoken_parts(chunks: list[str]) -> list[str]:
    """Escape literal text and repeat a tag span on both sides of a cut."""
    parts, open_tags = [], []
    for chunk in chunks:
        prefix = "".join(f"<{tag}>" for tag in open_tags)
        for tag in _MARKUP.findall(chunk):
            if tag.startswith("</"):
                open_tags = open_tags[:-1]
            elif tag.startswith("<"):
                open_tags.append(tag[1:-1])
        suffix = "".join(f"</{tag}>" for tag in reversed(open_tags))
        parts.append(prefix + _escape(chunk) + suffix)
    return parts


def _escape(text: str) -> str:
    return _MARKUP.sub(lambda match: match[1] or "\\" + match[0], text)


def _speak(text: str, voice_id: str, model: str, output_file: str, channels: int) -> None:
    """Save one part as WAV. Every attempt sends the same Idempotency-Key, and for 24 hours
    the API answers a repeated key with the first result, so a retry is not charged again."""
    api_key = get_aniwaffle_api_key()
    payload = {"text": text, "voice_id": voice_id, "model": model, "output_format": f"pcm_{_SAMPLE_RATE}"}
    headers = {"Idempotency-Key": str(uuid4())}
    reason = ""
    charged = False  # Whether an attempt may have been charged, whatever later answers say.
    for attempt in range(_MAX_ATTEMPTS):
        wait = 2
        try:
            status, response_headers, body = _request(
                "POST", "/tts", api_key, headers=headers, json=payload, timeout=(10, 120)
            )
        except requests.RequestException as exc:
            # Without a connection the text was not sent; otherwise only the answer may be lost.
            cause, peer = getattr(exc.args[0] if exc.args else None, "reason", None), "aniwaffle.com"
            if isinstance(cause, ProxyError):
                cause, peer = cause.original_error, "the proxy"
            if any(isinstance(arg, ssl.SSLCertVerificationError) for arg in getattr(cause, "args", ())):
                reason = f"the certificate of {peer} could not be verified"
                break
            charged |= not isinstance(cause, ConnectTimeoutError)
            reason = f"no complete answer from aniwaffle.com ({type(exc).__name__})"
        else:
            if status == 200 and body and response_headers.get("Content-Type", "").startswith("audio/pcm"):
                if response_headers.get("X-Audio-Channels", "1") != str(channels) or len(body) % (2 * channels):
                    raise RuntimeError(f"Aniwaffle: invalid {channels}-channel PCM response; {_CHARGED}")
                with wave.open(output_file, "wb") as wav:
                    wav.setparams((channels, 2, _SAMPLE_RATE, 0, "NONE", ""))
                    wav.writeframes(body)
                return
            # A missing account is refused before anything is generated.
            charged |= status in {200, 410} or status >= 500 and b"organization_account_missing" not in body
            if status == 410 and reason:
                break  # The first attempt of this key failed, and its reason says more.
            reason, final = _error_reason(status, body, api_key)
            # 409 (the first attempt still runs) and 429 name the time to wait.
            retry_after = response_headers.get("Retry-After", "")
            if final or not retry_after and status < 500:
                break
            wait = int(retry_after) if retry_after.isdecimal() else wait
            if wait > _MAX_WAIT_SECONDS:
                reason = f"{reason.rstrip('.')}; try again in {wait} s"
                break
        if attempt + 1 < _MAX_ATTEMPTS:
            logger.warning(f"Aniwaffle: {reason}, trying again in {wait} s")
            time.sleep(wait)
    # Unlike a None result, this text is shown next to the preview button and in a failed task.
    raise RuntimeError(f"Aniwaffle: {reason.rstrip('.')}; {_CHARGED}" if charged else f"Aniwaffle: {reason}")


def synthesize(text, voice_name, voice_rate, voice_file, voice_volume) -> Union[SubMaker, None]:
    voice_id = aniwaffle_voice_id(voice_name)
    if not voice_id:
        logger.error(f"Invalid Aniwaffle voice name format: {voice_name}")
        return None
    if not _USABLE_KEY.fullmatch(get_aniwaffle_api_key()):
        raise RuntimeError("Aniwaffle: the API key is not set or contains invalid characters")
    spec = TTS_PROVIDERS["aniwaffle"]
    model = config.aniwaffle.get("model_id") or spec.default_model
    if model not in spec.model_choices:
        raise RuntimeError(f"Aniwaffle: model_id must be one of {', '.join(spec.model_choices)}")
    tts_audio.warn_ignored_voice_rate("Aniwaffle", voice_rate)
    channels = 2 if model == ANIWAFFLE_STEREO_MODEL else 1
    if channels == 1 and any(tag.startswith(("<left:", "<right:", "<center>")) for tag in _MARKUP.findall(text)):
        raise RuntimeError("Aniwaffle: select Waffle Stereo to use position tags")
    chunks = _split(text)
    parts = _spoken_parts(chunks)
    started = 0

    def request_speech(_chunk, output_file):
        nonlocal started
        started += 1
        _speak(parts[started - 1], voice_id, model, output_file, channels)

    try:
        result = _chunked_tts("Aniwaffle", chunks, request_speech, ".wav", voice_file, channels=channels)
        if result is None and started:
            # Every request was answered: a local failure, and its cause is in the log.
            raise RuntimeError(f"Aniwaffle: the audio could not be saved or joined, see the log; {_CHARGED}")
        return result
    except RuntimeError as exc:
        if started < 2:
            raise
        raise RuntimeError(f"{str(exc).rstrip('.')}. {_EARLIER}") from exc
