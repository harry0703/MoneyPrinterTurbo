"""Kling, Google Vids, MiniMax and Mureka voices through useapi.net.

useapi.net is a third-party API that runs requests on accounts the user
connects to it.  Kling text-to-speech runs on the user's Kling account and uses
no Kling credits on any plan, including the free one.  Google Vids speech runs
on the user's Google account and uses one of the plan's monthly speech uses per
request.  MiniMax speech runs on the user's MiniMax Audio account and uses its
credits (the Hailuo/MiniMax web account, not a MiniMax developer API key), and
Mureka speech uses the Gold of the user's Mureka account.
``app.services.useapi_audio`` holds the HTTP client all four share with the
background music source.
"""

import math
import os
import re
import shutil
import tempfile
from collections.abc import Callable
from typing import Any, Union
from urllib.parse import urlencode

from edge_tts import SubMaker
from loguru import logger
from moviepy.audio.io.AudioFileClip import AudioFileClip

from app.config import config
from app.providers.tts import audio as tts_audio
from app.services import useapi_audio
from app.utils import utils


KLING_VOICE_PREFIX = "useapi-kling:"
VIDS_VOICE_PREFIX = "useapi-vids:"
MINIMAX_VOICE_PREFIX = "useapi-minimax:"
MUREKA_VOICE_PREFIX = "useapi-mureka:"
KLING_TTS_URL = f"{useapi_audio.DEFAULT_BASE_URL}/kling/tts/create"
KLING_VOICES_URL = f"{useapi_audio.DEFAULT_BASE_URL}/kling/tts/voices"
VIDS_SPEECH_URL = f"{useapi_audio.DEFAULT_BASE_URL}/google-vids/speech"
VIDS_JOBS_URL = f"{useapi_audio.DEFAULT_BASE_URL}/google-vids/jobs"
VIDS_MEDIA_URL = f"{useapi_audio.DEFAULT_BASE_URL}/google-vids/media"
MINIMAX_SPEECH_URL = f"{useapi_audio.DEFAULT_BASE_URL}/minimax/speech/create-mp3"
MINIMAX_VOICES_URL = f"{useapi_audio.DEFAULT_BASE_URL}/minimax/speech/voices/"
MINIMAX_CONFIG_URL = f"{useapi_audio.DEFAULT_BASE_URL}/minimax/speech/config/"
MINIMAX_ACCOUNTS_URL = f"{useapi_audio.DEFAULT_BASE_URL}/minimax/accounts"
MUREKA_ACCOUNTS_URL = f"{useapi_audio.DEFAULT_BASE_URL}/mureka/accounts"
MUREKA_SPEECH_URL = f"{useapi_audio.DEFAULT_BASE_URL}/mureka/speech"
MUREKA_VOICES_URL = f"{useapi_audio.DEFAULT_BASE_URL}/mureka/speech/voices/"
MUREKA_JOBS_URL = f"{useapi_audio.DEFAULT_BASE_URL}/mureka/jobs"

# Kling reads up to 5 minutes of speech per request.  Scripts are split at
# sentence boundaries so each request's estimated speech stays well below it.
KLING_TTS_CHUNK_SECONDS = 240
KLING_VOICES_TIMEOUT = (10, 30)
KLING_TTS_MIN_SPEED = 0.8
KLING_TTS_MAX_SPEED = 2.0
# Google Vids reads 1 to 2500 characters per request; each request uses one
# monthly speech use, so chunks are packed as full as the limit allows.
VIDS_SPEECH_MAX_CHARS = 2500
# MiniMax Speech 2.8 HD is the model its docs call current and the default.
# The one-call MP3 endpoint reads up to 3000 characters whatever the model
# allows (about four minutes), speed 0.5 to 2, one credit per character.
MINIMAX_SPEECH_MODEL = "speech-2.8-hd"
MINIMAX_SPEECH_MAX_CHARS = 3000
MINIMAX_SPEECH_MIN_SPEED = 0.5
MINIMAX_SPEECH_MAX_SPEED = 2.0
# Mureka reads up to 5000 characters per request and has no speed setting.
MUREKA_SPEECH_MAX_CHARS = 5000
# Voice lists are read page by page; these bound a list that never ends.
MINIMAX_VOICES_PAGE_SIZE = 500
VOICE_LIST_MAX_PAGES = 50
VOICE_LIST_TIMEOUT = (10, 30)
_MINIMAX_GENDERS = ("Female", "Male")
# The 30 Gemini voices Google Vids offers, in the order the Google Vids editor shows
# them: (Google Vids name, Google voice id, Google's style label).  GET /voices
# returns this fixed list; it needs no token.
VIDS_VOICES = (
    ("Nyla", "Achernar", "Soft"),
    ("Holt", "Charon", "Informative"),
    ("Knox", "Algieba", "Smooth"),
    ("Tyra", "Erinome", "Clear"),
    ("Paz", "Enceladus", "Breathy"),
    ("Umi", "Sadaltager", "Knowledgeable"),
    ("Jett", "Algenib", "Gravelly"),
    ("Elio", "Achird", "Friendly"),
    ("Lani", "Callirrhoe", "Easy-going"),
    ("Zeno", "Alnilam", "Firm"),
    ("Kaci", "Autonoe", "Bright"),
    ("Tova", "Aoede", "Breezy"),
    ("Lora", "Despina", "Smooth"),
    ("Fola", "Sulafat", "Warm"),
    ("Yori", "Zubenelgenubi", "Casual"),
    ("Iro", "Rasalgethi", "Informative"),
    ("Fira", "Leda", "Youthful"),
    ("Nyx", "Iapetus", "Clear"),
    ("Neo", "Puck", "Upbeat"),
    ("Baya", "Umbriel", "Easy-going"),
    ("Peli", "Laomedeia", "Upbeat"),
    ("Jacy", "Schedar", "Even"),
    ("Cale", "Orus", "Firm"),
    ("Orla", "Vindemiatrix", "Gentle"),
    ("Dori", "Sadachbia", "Lively"),
    ("Sani", "Zephyr", "Bright"),
    ("Kero", "Fenrir", "Excitable"),
    ("Saro", "Gacrux", "Mature"),
    ("Lito", "Kore", "Firm"),
    ("Vira", "Pulcherrima", "Forward"),
)

# An ASCII . ! ? ; ends a sentence only before whitespace or the end ("3.5
# percent" stays whole); an ASCII , or : ends a clause only before whitespace
# ("10,000" stays whole).  The CJK marks need no space after them.
_SENTENCE_END = re.compile(
    r"(?:[.!?;]+(?=[\"'”’」』)\]]*(?:\s|$))|[。！？；…]+)[\"'”’」』)\]]*\s*|\n+"
)
_CLAUSE_END = re.compile(r"[,:]\s+|[，、：]\s*|\s+")


def _pieces(text: str, boundary: re.Pattern) -> list[str]:
    """Split ``text`` after each boundary match, keeping every character."""
    pieces = []
    start = 0
    for match in boundary.finditer(text):
        if match.end() > start:
            pieces.append(text[start:match.end()])
            start = match.end()
    if start < len(text):
        pieces.append(text[start:])
    return pieces


def split_script(text: str, fits: Callable[[str], bool]) -> list[str]:
    """Split ``text`` into as few chunks as possible that each satisfy ``fits``.

    Chunks end at sentence boundaries; a sentence too long on its own is split
    at clause boundaries or spaces, and as a last resort between characters.
    The chunks keep the script order and, joined, read as the whole script.
    """
    text = str(text or "").strip()
    if not text:
        return []
    if fits(text):
        return [text]

    units: list[str] = []
    for sentence in _pieces(text, _SENTENCE_END):
        if fits(sentence.strip()):
            units.append(sentence)
            continue
        for clause in _pieces(sentence, _CLAUSE_END):
            if fits(clause.strip()):
                units.append(clause)
                continue
            piece = ""
            for char in clause:
                if piece and not fits((piece + char).strip()):
                    units.append(piece)
                    piece = ""
                piece += char
            if piece:
                units.append(piece)

    chunks: list[str] = []
    current = ""
    for unit in units:
        if current and not fits((current + unit).strip()):
            chunks.append(current.strip())
            current = ""
        current += unit
    if current.strip():
        chunks.append(current.strip())
    return [chunk for chunk in chunks if chunk]


def kling_voices(api_token: str) -> list[dict[str, Any]]:
    """List Kling's text-to-speech voices: speaker id, name and emotions.

    The creation page waits for this list, so it is requested once with a short
    timeout; the page keeps the previous list and offers a refresh button.
    """
    body = useapi_audio.get_json(
        KLING_VOICES_URL, api_token, attempts=1, timeout=KLING_VOICES_TIMEOUT
    )
    entries = body.get("ttsList") if isinstance(body, dict) else None
    if not isinstance(entries, list):
        raise useapi_audio.UseAPIAudioError("useapi.net returned no Kling voice list")
    voices = []
    seen = set()
    for entry in entries:
        if not isinstance(entry, dict):
            continue
        speaker_id = str(entry.get("speakerId") or "").strip()
        if not speaker_id or speaker_id in seen or ":" in speaker_id:
            continue
        seen.add(speaker_id)
        emotions = [
            str(item.get("key")).strip()
            for item in entry.get("emotions") or []
            if isinstance(item, dict) and item.get("enable") and item.get("key")
        ]
        voices.append(
            {
                "speaker_id": speaker_id,
                "name": str(entry.get("name") or speaker_id).strip(),
                "emotions": emotions,
            }
        )
    return voices


def _speed_in_range(voice_rate: Any, minimum: float, maximum: float, service: str) -> float:
    """Keep MPT's speed inside the range ``service`` accepts, saying so when it is moved."""
    try:
        speed = float(voice_rate)
    except (TypeError, ValueError, OverflowError):
        return 1.0
    if not math.isfinite(speed) or speed <= 0:
        return 1.0
    accepted = min(max(speed, minimum), maximum)
    if accepted != speed:
        logger.warning(
            f"{service} supports speeds {minimum} to {maximum}; "
            f"using {accepted} instead of {speed}"
        )
    return round(accepted, 2)


def kling_speed(voice_rate: Any) -> float:
    """Keep MPT's speed inside the 0.8-2.0 range Kling accepts."""
    return _speed_in_range(
        voice_rate, KLING_TTS_MIN_SPEED, KLING_TTS_MAX_SPEED, "Kling text-to-speech"
    )


def minimax_speed(voice_rate: Any) -> float:
    """Keep MPT's speed inside the 0.5-2.0 range MiniMax speech accepts."""
    return _speed_in_range(
        voice_rate, MINIMAX_SPEECH_MIN_SPEED, MINIMAX_SPEECH_MAX_SPEED, "MiniMax speech"
    )


def _is_audio_link(value: Any) -> bool:
    return isinstance(value, str) and value.startswith(("http://", "https://"))


def kling_tts(
    text: str,
    speaker_id: str,
    output_path: str,
    speed: float = 1.0,
    emotion: str = "",
) -> None:
    """Read ``text`` with a Kling voice and save the MP3 to ``output_path``."""
    api_token = useapi_audio.require_api_key()
    text = str(text or "").strip()
    speaker_id = str(speaker_id or "").strip()
    if not text or not speaker_id:
        raise useapi_audio.UseAPIAudioError("Kling text-to-speech needs text and a voice")
    payload: dict[str, Any] = {
        "speakerId": speaker_id,
        "text": text,
        "speed": kling_speed(speed),
    }
    emotion = str(emotion or "").strip()
    if emotion:
        payload["emotion"] = emotion
    logger.info(
        "start useapi.net Kling text-to-speech: "
        f"voice={speaker_id}, speed={payload['speed']}, characters={len(text)}"
    )
    response = useapi_audio.post(KLING_TTS_URL, payload, api_token)
    body = useapi_audio.check_submission(response, api_token, "Kling text-to-speech")
    status = str(body.get("status_name") or "").strip().lower()
    audio_url = body.get("resource")
    if status == "failed" or body.get("error"):
        raise useapi_audio.UseAPIAudioError(
            "useapi.net Kling text-to-speech failed: "
            f"{useapi_audio.payload_error(body, 200, api_token)}"
        )
    if not _is_audio_link(audio_url):
        raise useapi_audio.UseAPIAudioUnconfirmedError(
            "useapi.net Kling text-to-speech returned no audio link"
        )
    useapi_audio.download(audio_url, output_path)


def vids_voice_name(voice: str) -> str:
    """The Google Vids name for a Google Vids name or Google voice id, case-insensitive."""
    wanted = str(voice or "").strip().lower()
    for name, voice_id, _style in VIDS_VOICES:
        if wanted in {name.lower(), voice_id.lower()}:
            return name
    return ""


def vids_speech(text: str, voice: str, output_path: str) -> None:
    """Read ``text`` with a Google Vids voice and save the WAV to ``output_path``."""
    api_token = useapi_audio.require_api_key()
    text = str(text or "").strip()
    if not text:
        raise useapi_audio.UseAPIAudioError("Google Vids speech needs text")
    if len(text) > VIDS_SPEECH_MAX_CHARS:
        raise useapi_audio.UseAPIAudioError(
            f"Google Vids speech reads up to {VIDS_SPEECH_MAX_CHARS} characters "
            "per request"
        )
    name = vids_voice_name(voice)
    if not name:
        raise useapi_audio.UseAPIAudioError(f"Unknown Google Vids voice: {voice}")
    logger.info(
        "start useapi.net Google Vids speech: "
        f"voice={name}, characters={len(text)}"
    )
    response = useapi_audio.post(VIDS_SPEECH_URL, {"script": text, "voice": name}, api_token)
    body = useapi_audio.check_submission(response, api_token, "Google Vids speech")
    job_id = str(body.get("jobid") or "").strip()
    status = str(body.get("status") or "").strip().lower()
    if status != "completed":
        if status in useapi_audio.FAILURE_STATUSES:
            raise useapi_audio.UseAPIAudioError(
                "useapi.net Google Vids speech failed: "
                f"{useapi_audio.payload_error(body, 200, api_token)}",
                job_id=job_id,
            )
        if not job_id:
            raise useapi_audio.UseAPIAudioUnconfirmedError(
                "useapi.net accepted the speech request without a job id"
            )
        # A sync request still running after about 100 seconds answers 202.
        body = useapi_audio.wait_for_job(f"{VIDS_JOBS_URL}/{useapi_audio.path_segment(job_id)}", api_token, job_id)
        if body is None:
            raise useapi_audio.UseAPIAudioError(
                f"useapi.net Google Vids speech job failed: id={useapi_audio.safe_job_id(job_id)}",
                job_id=job_id,
            )
    result = body.get("result") if isinstance(body.get("result"), dict) else {}
    media_id = str(result.get("mediaId") or "").strip()
    if not media_id:
        raise useapi_audio.UseAPIAudioUnconfirmedError(
            f"useapi.net Google Vids speech completed without audio: id={useapi_audio.safe_job_id(job_id)}",
            job_id=job_id,
        )
    # Google Vids files are temporary at Google, so useapi_audio.download right away.
    useapi_audio.download(
        f"{VIDS_MEDIA_URL}/{useapi_audio.path_segment(media_id)}",
        output_path,
        api_token=api_token,
        job_id=job_id,
    )


def minimax_speech(
    text: str, voice_id: str, output_path: str, speed: float = 1.0, account: str = ""
) -> None:
    """Read ``text`` with a MiniMax voice and save the MP3 to ``output_path``.

    ``speech/create-mp3`` answers with the whole clip's MP3 link in one call,
    so nothing is streamed and a cut-off answer is an unreadable one.
    ``account`` names the MiniMax Audio account; useapi.net requires it when
    several are connected, so a caller reads it once with
    :func:`_pick_speech_account`.
    """
    api_token = useapi_audio.require_api_key()
    text = str(text or "").strip()
    voice_id = str(voice_id or "").strip()
    if not text or not voice_id:
        raise useapi_audio.UseAPIAudioError("MiniMax speech needs text and a voice")
    if len(text) > MINIMAX_SPEECH_MAX_CHARS:
        raise useapi_audio.UseAPIAudioError(
            f"MiniMax speech reads up to {MINIMAX_SPEECH_MAX_CHARS} characters "
            "per request"
        )
    payload: dict[str, Any] = {
        "text": text,
        "voice_id": voice_id,
        "model": MINIMAX_SPEECH_MODEL,
        "speed": minimax_speed(speed),
    }
    if account:
        payload["account"] = account
    logger.info(
        "start useapi.net MiniMax speech: "
        f"voice={voice_id}, model={MINIMAX_SPEECH_MODEL}, speed={payload['speed']}, "
        f"characters={len(text)}"
    )
    response = useapi_audio.post(MINIMAX_SPEECH_URL, payload, api_token)
    body = useapi_audio.check_submission(response, api_token, "MiniMax speech")
    audio_url = body.get("audio_url")
    if body.get("error"):
        raise useapi_audio.UseAPIAudioError(
            "useapi.net MiniMax speech failed: "
            f"{useapi_audio.payload_error(body, 200, api_token)}"
        )
    if not _is_audio_link(audio_url):
        raise useapi_audio.UseAPIAudioUnconfirmedError(
            "useapi.net MiniMax speech returned no audio link"
        )
    useapi_audio.download(audio_url, output_path, api_token=api_token)


def mureka_speech(text: str, voice_id: str, output_path: str, account: str = "") -> None:
    """Read ``text`` with a Mureka voice and save the MP3 to ``output_path``.

    The request runs as a background job (``async``), so a long answer never
    depends on one open connection; its job is then polled until it ends.
    ``account`` names the Mureka account; useapi.net requires it when several
    are connected.
    """
    api_token = useapi_audio.require_api_key()
    text = str(text or "").strip()
    voice_id = str(voice_id or "").strip()
    if not text:
        raise useapi_audio.UseAPIAudioError("Mureka speech needs text")
    if not voice_id.isdigit():
        raise useapi_audio.UseAPIAudioError(f"Unknown Mureka voice: {voice_id}")
    if len(text) > MUREKA_SPEECH_MAX_CHARS:
        raise useapi_audio.UseAPIAudioError(
            f"Mureka speech reads up to {MUREKA_SPEECH_MAX_CHARS} characters "
            "per request"
        )
    logger.info(
        f"start useapi.net Mureka speech: voice={voice_id}, characters={len(text)}"
    )
    payload: dict[str, Any] = {"text": text, "voice_id": int(voice_id), "async": True}
    if account:
        payload["account"] = account
    response = useapi_audio.post(MUREKA_SPEECH_URL, payload, api_token)
    body = useapi_audio.check_submission(response, api_token, "Mureka speech")
    job_id = str(body.get("jobid") or "").strip()
    status = str(body.get("status") or "").strip().lower()
    if body.get("error") or status in useapi_audio.FAILURE_STATUSES:
        raise useapi_audio.UseAPIAudioError(
            "useapi.net Mureka speech failed: "
            f"{useapi_audio.payload_error(body, 200, api_token)}",
            job_id=job_id,
        )
    result = body
    if not _is_audio_link(result.get("mp3_url")):
        if not job_id:
            raise useapi_audio.UseAPIAudioUnconfirmedError(
                "useapi.net accepted the speech request without a job id"
            )
        result = useapi_audio.wait_for_job(
            f"{MUREKA_JOBS_URL}/{useapi_audio.path_segment(job_id)}", api_token, job_id
        )
        if result is None:
            raise useapi_audio.UseAPIAudioError(
                f"useapi.net Mureka speech job failed: id={useapi_audio.safe_job_id(job_id)}",
                job_id=job_id,
            )
        answer = result.get("response")
        result = answer if isinstance(answer, dict) else {}
    audio_url = result.get("mp3_url")
    if not _is_audio_link(audio_url):
        raise useapi_audio.UseAPIAudioUnconfirmedError(
            f"useapi.net Mureka speech completed without audio: id={useapi_audio.safe_job_id(job_id)}",
            job_id=job_id,
        )
    useapi_audio.download(audio_url, output_path, api_token=api_token, job_id=job_id)


def parse_kling_speaker_id(voice_name: str | None) -> str:
    """The Kling speakerId in ``useapi-kling:<speakerId>[:<name>]``."""
    if not isinstance(voice_name, str) or not voice_name.startswith(KLING_VOICE_PREFIX):
        return ""
    return voice_name.split(":", 2)[1].strip()


def parse_vids_voice_name(voice_name: str | None) -> str:
    """The voice in ``useapi-vids:<Name>[-<Style>]``, by its Google Vids name."""
    if not isinstance(voice_name, str) or not voice_name.startswith(VIDS_VOICE_PREFIX):
        return ""
    name = voice_name.removeprefix(VIDS_VOICE_PREFIX).split("-", 1)[0].strip()
    return vids_voice_name(name) or name


def parse_minimax_voice_id(voice_name: str | None) -> str:
    """The MiniMax voice_id in ``useapi-minimax:<voice_id>[:<label>]``."""
    if not isinstance(voice_name, str) or not voice_name.startswith(MINIMAX_VOICE_PREFIX):
        return ""
    return voice_name.split(":", 2)[1].strip()


def parse_mureka_voice_id(voice_name: str | None) -> str:
    """The numeric Mureka voice id in ``useapi-mureka:<id>[:<label>]``, or empty."""
    if not isinstance(voice_name, str) or not voice_name.startswith(MUREKA_VOICE_PREFIX):
        return ""
    voice_id = voice_name.split(":", 2)[1].strip()
    return voice_id if voice_id.isascii() and voice_id.isdigit() else ""


def _minimax_audio_account(account: dict[str, Any]) -> bool:
    return account.get("supportAudio") is not False


def _pick_speech_account(
    provider: str, url: str, label: str, usable=None
) -> str | None:
    """The account every part of one narration runs on, read once and free.

    Returns ``None`` after logging the reason when no account works, so
    nothing paid has been requested yet.
    """
    try:
        return useapi_audio.first_working_account(
            url, label, useapi_audio.require_api_key(), usable
        )
    except useapi_audio.UseAPIAudioError as exc:
        logger.error(f"{provider} failed: {useapi_audio.safe_text(exc)}")
        return None


def minimax_voices(api_token: str) -> list[dict[str, Any]]:
    """List every MiniMax system voice: voice id, name, language and gender.

    The language and gender come from the voice's tags; which tags are
    languages is read from the account's speech config.  Every page is read:
    a list that cannot be completed raises instead of being returned short.
    """
    # With several accounts connected every call has to name the account.
    account = useapi_audio.first_working_account(
        MINIMAX_ACCOUNTS_URL, "MiniMax", api_token, usable=_minimax_audio_account,
        attempts=1, timeout=VOICE_LIST_TIMEOUT,
    )
    config_body = useapi_audio.get_json(
        f"{MINIMAX_CONFIG_URL}?{urlencode({'account': account})}",
        api_token, attempts=1, timeout=VOICE_LIST_TIMEOUT,
    )
    tags = config_body.get("voice_tag_language") if isinstance(config_body, dict) else None
    if not isinstance(tags, list):
        raise useapi_audio.UseAPIAudioError("useapi.net returned no MiniMax language list")
    languages = {
        str(item.get("tag_name")).strip()
        for item in tags
        if isinstance(item, dict) and item.get("tag_name")
    }
    voices: list[dict[str, Any]] = []
    seen = set()
    for page in range(1, VOICE_LIST_MAX_PAGES + 1):
        query = urlencode(
            {"page": page, "page_size": MINIMAX_VOICES_PAGE_SIZE, "account": account}
        )
        body = useapi_audio.get_json(
            f"{MINIMAX_VOICES_URL}?{query}",
            api_token, attempts=1, timeout=VOICE_LIST_TIMEOUT,
        )
        entries = body.get("voice_list") if isinstance(body, dict) else None
        if not isinstance(entries, list):
            raise useapi_audio.UseAPIAudioError("useapi.net returned no MiniMax voice list")
        for entry in entries:
            if not isinstance(entry, dict):
                continue
            voice_id = str(entry.get("voice_id") or "").strip()
            if not voice_id or voice_id in seen or ":" in voice_id:
                continue
            seen.add(voice_id)
            entry_tags = [
                str(tag).strip() for tag in entry.get("tag_list") or [] if isinstance(tag, str)
            ]
            voices.append(
                {
                    "voice_id": voice_id,
                    "name": str(entry.get("voice_name") or voice_id).strip(),
                    "language": next((tag for tag in entry_tags if tag in languages), ""),
                    "gender": next((tag for tag in entry_tags if tag in _MINIMAX_GENDERS), ""),
                }
            )
        if not body.get("has_more"):
            return voices
        if not entries:
            raise useapi_audio.UseAPIAudioError(
                "useapi.net MiniMax voice list has more pages but returned none"
            )
    raise useapi_audio.UseAPIAudioError("useapi.net MiniMax voice list has too many pages")


def mureka_voices(api_token: str) -> list[dict[str, Any]]:
    """List every built-in Mureka speech voice: id, title and language.

    Pages follow ``last_id`` while ``more`` is true; a list that cannot be
    completed raises instead of being returned short.
    """
    account = useapi_audio.first_working_account(
        MUREKA_ACCOUNTS_URL, "Mureka", api_token,
        attempts=1, timeout=VOICE_LIST_TIMEOUT,
    )
    voices: list[dict[str, Any]] = []
    seen = set()
    last_id = None
    for _page in range(VOICE_LIST_MAX_PAGES):
        query = {} if last_id is None else {"last_id": last_id}
        url = f"{MUREKA_VOICES_URL}?{urlencode({**query, 'account': account})}"
        body = useapi_audio.get_json(url, api_token, attempts=1, timeout=VOICE_LIST_TIMEOUT)
        entries = body.get("list") if isinstance(body, dict) else None
        if not isinstance(entries, list):
            raise useapi_audio.UseAPIAudioError("useapi.net returned no Mureka voice list")
        for entry in entries:
            voice_id = entry.get("id") if isinstance(entry, dict) else None
            if not isinstance(voice_id, int) or isinstance(voice_id, bool) or voice_id <= 0:
                continue
            if voice_id in seen:
                continue
            seen.add(voice_id)
            voices.append(
                {
                    "voice_id": str(voice_id),
                    "name": str(entry.get("title") or voice_id).strip(),
                    "language": str(entry.get("language") or "").strip(),
                }
            )
        if not body.get("more"):
            return voices
        next_id = body.get("last_id")
        if not isinstance(next_id, int) or isinstance(next_id, bool) or next_id == last_id:
            raise useapi_audio.UseAPIAudioError(
                "useapi.net Mureka voice list has more pages but no way to reach them"
            )
        last_id = next_id
    raise useapi_audio.UseAPIAudioError("useapi.net Mureka voice list has too many pages")


def minimax_voice_id(entry: dict[str, Any]) -> str:
    """The saved voice ID of one :func:`minimax_voices` entry.

    The label after the voice id shows the name, language and gender; only the
    voice id is ever sent to useapi.net.
    """
    label = entry["name"]
    if entry["language"]:
        label = f"{label} ({entry['language']})"
    if entry["gender"]:
        label = f"{label}-{entry['gender']}"
    return f"{MINIMAX_VOICE_PREFIX}{entry['voice_id']}:{label}"


def mureka_voice_id(entry: dict[str, Any]) -> str:
    """The saved voice ID of one :func:`mureka_voices` entry."""
    label = entry["name"]
    if entry["language"]:
        label = f"{label} ({entry['language']})"
    return f"{MUREKA_VOICE_PREFIX}{entry['voice_id']}:{label}"


def _complete_catalog(load: Callable[[str], list[dict[str, Any]]], api_token: str, what: str):
    if not api_token:
        return None
    try:
        return load(api_token)
    except useapi_audio.UseAPIAudioError as exc:
        logger.warning(f"useapi.net {what} voice list failed: {exc}")
        return None


def get_minimax_voice_catalog(api_token: str) -> list[dict[str, Any]] | None:
    """Return the complete MiniMax voice list (possibly empty), or None on failure."""
    return _complete_catalog(minimax_voices, api_token, "MiniMax")


def get_mureka_voice_catalog(api_token: str) -> list[dict[str, Any]] | None:
    """Return the complete Mureka voice list (possibly empty), or None on failure."""
    return _complete_catalog(mureka_voices, api_token, "Mureka")


def kling_voice_id(entry: dict[str, Any]) -> str:
    """The saved voice ID of one :func:`kling_voices` entry."""
    return f"{KLING_VOICE_PREFIX}{entry['speaker_id']}:{entry['name']}"


def get_kling_voice_catalog(api_token: str) -> list[dict[str, Any]] | None:
    """Return the complete Kling voice list (possibly empty), or None on failure."""
    return _complete_catalog(kling_voices, api_token, "Kling")


def get_vids_voices() -> list[str]:
    """Return the fixed Google Vids voices as ``useapi-vids:<Name>-<Style>``."""
    return [f"{VIDS_VOICE_PREFIX}{name}-{style}" for name, _voice_id, style in VIDS_VOICES]


def _encode_narration(source_file: str, output_file: str) -> bool:
    """Re-encode one validated part into the container ``output_file`` names."""
    from app.services import voice

    codec = (
        ["-codec:a", "pcm_s16le"]
        if output_file.lower().endswith(".wav")
        else ["-codec:a", "libmp3lame", "-q:a", "4"]
    )
    # The same input whitelists as bgm.py keep downloaded content from making
    # FFmpeg read other files.
    command = [
        utils.get_ffmpeg_binary(), "-nostdin", "-v", "error", "-y",
        "-protocol_whitelist", useapi_audio.AUDIO_PROTOCOL_WHITELIST,
        "-format_whitelist", useapi_audio.AUDIO_FORMAT_WHITELIST,
        "-i", source_file, "-vn", *codec,
    ]
    return voice._publish_tts_ffmpeg_output(command, output_file, "useapi.net audio encode")


def _join_narration(part_files: list[str], output_file: str, channels: int) -> bool:
    # The pause-tag path already joins parts sample-accurately. voice.py imports
    # every provider, so its helpers are imported at call time.
    from app.services import voice

    return voice._concat_audio_files(part_files, output_file, channels=channels)


def _audio_duration(file_path: str) -> float:
    with AudioFileClip(file_path) as clip:
        duration = float(clip.duration)
    if not math.isfinite(duration) or duration <= 0:
        raise ValueError("the audio has an invalid duration")
    return duration


def _chunked_tts(
    provider: str,
    chunks: list[str],
    request_speech: Callable[[str, str], None],
    chunk_suffix: str,
    voice_file: str,
    *,
    channels: int = 1,
) -> Union[SubMaker, None]:
    """Read script parts in order, join them and build the subtitle timing.

    useapi.net returns no word timing, so, like Gemini and ElevenLabs, a part's
    sentences share its measured duration by character count.  Timing is kept
    per part, so a script split into several requests stays aligned across the
    joins.  ``voice_file`` is replaced only by a complete, decodable narration.
    """
    if not chunks:
        logger.error(f"{provider} has no text to read")
        return None
    tts_audio.ensure_file_path_exists(voice_file)
    output_dir = os.path.dirname(os.path.abspath(voice_file))
    output_suffix = os.path.splitext(voice_file)[1] or ".mp3"
    try:
        with tempfile.TemporaryDirectory(prefix=".useapi-tts-", dir=output_dir) as temp_dir:
            chunk_files = []
            chunk_durations = []
            for index, chunk in enumerate(chunks):
                chunk_file = os.path.join(temp_dir, f"chunk_{index}{chunk_suffix}")
                if len(chunks) > 1:
                    logger.info(f"{provider}: reading part {index + 1}/{len(chunks)}")
                request_speech(chunk, chunk_file)
                tts_audio.validate_remote_tts_audio(chunk_file)
                chunk_durations.append(_audio_duration(chunk_file))
                chunk_files.append(chunk_file)

            staged_file = os.path.join(temp_dir, f"narration{output_suffix}")
            if len(chunk_files) > 1:
                written = _join_narration(chunk_files, staged_file, channels)
            elif chunk_suffix.lower() == output_suffix.lower():
                shutil.copyfile(chunk_files[0], staged_file)
                written = True
            else:
                written = _encode_narration(chunk_files[0], staged_file)
            if not written:
                logger.error(f"{provider}: failed to write the narration audio")
                return None
            total_duration = _audio_duration(staged_file)
            os.replace(staged_file, voice_file)
    except (useapi_audio.UseAPIAudioError, OSError, ValueError) as exc:
        logger.error(f"{provider} failed: {useapi_audio.safe_text(exc)}")
        return None

    # Spread the measured total over the parts so the last subtitle ends with
    # the audio even when re-encoding shifted the length slightly.
    scale = total_duration / sum(chunk_durations)
    sub_maker = tts_audio.ensure_legacy_submaker_fields(SubMaker())
    offset_100ns = 0
    for chunk, chunk_duration in zip(chunks, chunk_durations):
        chunk_maker = tts_audio.populate_legacy_submaker_with_full_text(
            SubMaker(), chunk, chunk_duration * scale
        )
        for sentence, (start, end) in zip(chunk_maker.subs, chunk_maker.offset):
            sub_maker.subs.append(sentence)
            sub_maker.offset.append((start + offset_100ns, end + offset_100ns))
        offset_100ns += int(chunk_duration * scale * 10000000)
    logger.success(f"{provider} succeeded: {voice_file}")
    return sub_maker


def _kling_chunk_fits(chunk: str, speed: float) -> bool:
    from app.services import voice

    # The no-voice estimate covers CJK, Latin and other scripts; slower speech
    # lasts longer, so it is divided by the speed.
    return voice.estimate_no_voice_duration(chunk) / speed <= KLING_TTS_CHUNK_SECONDS


def synthesize_kling(text, voice_name, voice_rate, voice_file, voice_volume):
    """Read the script with the Kling voice in ``useapi-kling:<speakerId>[:<name>]``."""
    speaker_id = parse_kling_speaker_id(voice_name)
    if not speaker_id:
        logger.error(f"Invalid useapi.net Kling voice name format: {voice_name}")
        return None
    speed = kling_speed(voice_rate)
    emotion = str(config.app.get("useapi_kling_tts_emotion", "") or "").strip()
    return _chunked_tts(
        "useapi.net Kling TTS",
        split_script(text, lambda chunk: _kling_chunk_fits(chunk, speed)),
        lambda chunk, path: kling_tts(chunk, speaker_id, path, speed=speed, emotion=emotion),
        ".mp3",
        voice_file,
    )


def synthesize_vids(text, voice_name, voice_rate, voice_file, voice_volume):
    """Read the script with the Google Vids voice in ``useapi-vids:<Name>[-<Style>]``."""
    name = parse_vids_voice_name(voice_name)
    if not name:
        logger.error(f"Invalid useapi.net Google Vids voice name format: {voice_name}")
        return None
    tts_audio.warn_ignored_voice_rate("Google Vids speech", voice_rate)
    return _chunked_tts(
        "useapi.net Google Vids speech",
        split_script(text, lambda chunk: len(chunk) <= VIDS_SPEECH_MAX_CHARS),
        lambda chunk, path: vids_speech(chunk, name, path),
        ".wav",
        voice_file,
    )


def synthesize_minimax(text, voice_name, voice_rate, voice_file, voice_volume):
    """Read the script with the MiniMax voice in ``useapi-minimax:<voice_id>[:<label>]``."""
    voice_id = parse_minimax_voice_id(voice_name)
    if not voice_id:
        logger.error(f"Invalid useapi.net MiniMax voice name format: {voice_name}")
        return None
    speed = minimax_speed(voice_rate)
    chunks = split_script(text, lambda chunk: len(chunk) <= MINIMAX_SPEECH_MAX_CHARS)
    account = None
    if chunks:
        account = _pick_speech_account(
            "useapi.net MiniMax speech", MINIMAX_ACCOUNTS_URL, "MiniMax",
            _minimax_audio_account,
        )
        if account is None:
            return None
    return _chunked_tts(
        "useapi.net MiniMax speech",
        chunks,
        lambda chunk, path: minimax_speech(
            chunk, voice_id, path, speed=speed, account=account or ""
        ),
        ".mp3",
        voice_file,
    )


def synthesize_mureka(text, voice_name, voice_rate, voice_file, voice_volume):
    """Read the script with the Mureka voice in ``useapi-mureka:<id>[:<label>]``."""
    voice_id = parse_mureka_voice_id(voice_name)
    if not voice_id:
        logger.error(f"Invalid useapi.net Mureka voice name format: {voice_name}")
        return None
    tts_audio.warn_ignored_voice_rate("Mureka speech", voice_rate)
    chunks = split_script(text, lambda chunk: len(chunk) <= MUREKA_SPEECH_MAX_CHARS)
    account = None
    if chunks:
        account = _pick_speech_account(
            "useapi.net Mureka speech", MUREKA_ACCOUNTS_URL, "Mureka"
        )
        if account is None:
            return None
    return _chunked_tts(
        "useapi.net Mureka speech",
        chunks,
        lambda chunk, path: mureka_speech(chunk, voice_id, path, account=account or ""),
        ".mp3",
        voice_file,
    )
