"""ElevenLabs speech synthesis and paginated favorite voices."""

import json
import math
import os
import tempfile
import time
from typing import Union

import requests
from edge_tts import SubMaker
from loguru import logger

from app.config import config
from moviepy.audio.io.AudioFileClip import AudioFileClip
from app.providers.tts import audio as tts_audio
from app.providers.tts.registry import ELEVENLABS_TTS_DEFAULT_MODEL, resolve_fallback_credential
from app.utils.request_logging import trace_http_call


_ELEVENLABS_TTS_MAX_AUDIO_BYTES = 50 * 1024 * 1024
_ELEVENLABS_TTS_MAX_ERROR_BYTES = 4096


def get_elevenlabs_voices(api_key: str) -> list[str] | None:
    """Return a complete catalog (possibly empty), or None on failure."""
    if not api_key:
        return None
    try:
        url = "https://api.elevenlabs.io/v2/voices"
        params = {"is_favorite": "true", "page_size": 100}
        headers = {"xi-api-key": api_key}
        # Requests preserves custom xi-api-key headers across redirects. Keep
        # the key on the provider endpoint even if it responds with a redirect.
        result = []
        seen_voices = set()
        seen_tokens = set()
        deadline = time.monotonic() + 30.0
        # v2 catalogs are paginated even when page_size is at its maximum.
        # Retain the fixed endpoint and no-redirect credential boundary.
        for _ in range(100):
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                logger.warning("ElevenLabs voice catalog time budget exhausted")
                return None
            phase_timeout = min(10.0, remaining / 2.0)
            response = trace_http_call(
                "GET", requests.get,
                url, params=dict(params), headers=headers,
                timeout=(phase_timeout, phase_timeout), allow_redirects=False,
            )
            try:
                if response.status_code != 200:
                    logger.warning(
                        f"ElevenLabs voices fetch failed with status {response.status_code}"
                    )
                    return None
                data = response.json()
            finally:
                response.close()
            if not isinstance(data, dict) or not isinstance(data.get("voices"), list):
                return None
            for entry in data["voices"]:
                if not isinstance(entry, dict):
                    continue
                identity = entry.get("voice_id")
                name = entry.get("name")
                if (
                    isinstance(identity, str) and identity
                    and isinstance(name, str) and name
                    and entry.get("status") != "disabled"
                    and identity not in seen_voices
                ):
                    seen_voices.add(identity)
                    result.append(f"elevenlabs:{identity}:{name}")
            token = data.get("next_page_token")
            has_more = data.get("has_more", False)
            if not isinstance(has_more, bool):
                return None
            if not has_more:
                # An omitted flag is accepted for an unpaginated response,
                # but a cursor without the flag cannot establish completion.
                if "has_more" not in data and token:
                    return None
                return result
            if not isinstance(token, str) or not token:
                return None
            if token in seen_tokens:
                logger.warning("ElevenLabs voice catalog repeated a page token")
                return None
            seen_tokens.add(token)
            params["next_page_token"] = token
        else:
            logger.warning("ElevenLabs voice catalog page limit reached")
            return None
    except Exception as e:
        logger.warning(f"ElevenLabs voices fetch failed ({type(e).__name__})")
        return None


def get_elevenlabs_api_key() -> str:
    """
    读取 ElevenLabs TTS 使用的 API Key。

    配置文件优先，环境变量仅作为未配置时的后备来源。WebUI 和配乐功能已经
    支持 ``ELEVENLABS_API_KEY``，TTS 必须使用相同规则，否则仅通过容器环境
    变量部署时，音色列表可正常加载，真正合成语音却会误报未配置 Key。
    """
    return resolve_fallback_credential(
        "elevenlabs", {"elevenlabs": config.elevenlabs}, os.environ
    )


def elevenlabs_tts(
    text: str,
    voice_id: str,
    voice_file: str,
    voice_rate: float = 1.0,
    voice_volume: float = 1.0,
    model_id: str = "",
) -> Union[SubMaker, None]:
    text = (text or "").strip()
    if not text:
        logger.error("ElevenLabs TTS text is empty")
        return None

    api_key = get_elevenlabs_api_key()
    if not api_key:
        logger.error("ElevenLabs API key is not set")
        return None

    if not model_id:
        model_id = config.elevenlabs.get("model_id", ELEVENLABS_TTS_DEFAULT_MODEL)

    url = f"https://api.elevenlabs.io/v1/text-to-speech/{voice_id}"
    headers = {
        "xi-api-key": api_key,
        "Content-Type": "application/json",
    }
    payload = {
        "text": text,
        "model_id": model_id,
        "voice_settings": {
            "stability": 0.5,
            "similarity_boost": 0.75,
            "style": 0.0,
            "use_speaker_boost": True,
        },
    }

    # The live v2 endpoint rejects speeds outside 0.7–1.2; v3 supports
    # the wider REST range. Never silently clamp a selected UI/API speed.
    minimum_speed, maximum_speed = (0.25, 4.0) if model_id == "eleven_v3" else (0.7, 1.2)
    speed_error = (
        f"ElevenLabs model {model_id} speech speed must be between "
        f"{minimum_speed} and {maximum_speed}; choose a finite supported speed "
        "or use eleven_v3 for a wider range"
    )
    try:
        speed = float(voice_rate) if voice_rate is not None else 1.0
    except (TypeError, ValueError, OverflowError):
        logger.error(speed_error)
        return None
    if speed != 1.0 and model_id in {"eleven_v4", "eleven_v4_turbo"}:
        logger.error(f"ElevenLabs model {model_id} does not support speech speed; use 1.0 or a v2/v3 model")
        return None
    if not math.isfinite(speed) or not minimum_speed <= speed <= maximum_speed:
        logger.error(speed_error)
        return None
    if speed != 1.0:
        payload["voice_settings"]["speed"] = speed

    # Errors where retrying will never help (auth/access/validation failures).
    _NON_RETRYABLE_CODES = {401, 403, 422}
    _NON_RETRYABLE_STATUSES = {"voice_disabled", "voice_access_denied", "unauthorized", "invalid_voice_settings"}

    for i in range(3):
        response = None
        temp_path = None
        try:
            logger.info(f"start elevenlabs tts, voice_id: {voice_id}, try: {i + 1}")
            tts_audio.ensure_file_path_exists(voice_file)

            response = trace_http_call(
                "POST", requests.post,
                url,
                json=payload,
                headers=headers,
                timeout=60,
                stream=True,
                allow_redirects=False,
            )
            if 300 <= response.status_code < 400:
                # A paid request may already have reached the provider. Do not
                # follow the redirect with our key or resubmit the generation.
                logger.error("ElevenLabs TTS returned a redirect; stop paid retries")
                return None
            if response.status_code != 200:
                error_status = ""
                error_bytes = bytearray()
                try:
                    for chunk in response.iter_content(chunk_size=4096):
                        error_bytes.extend(
                            chunk[:_ELEVENLABS_TTS_MAX_ERROR_BYTES - len(error_bytes)]
                        )
                        if len(error_bytes) >= _ELEVENLABS_TTS_MAX_ERROR_BYTES:
                            break
                    detail = json.loads(error_bytes).get("detail", {})
                    if isinstance(detail, dict):
                        status = detail.get("status")
                        if isinstance(status, str) and status in _NON_RETRYABLE_STATUSES:
                            error_status = status
                except (ValueError, TypeError, AttributeError, requests.RequestException):
                    pass
                if response.status_code in _NON_RETRYABLE_CODES or error_status:
                    logger.error(
                        f"ElevenLabs TTS failed (non-retryable) — voice_id: {voice_id}, "
                        f"status: {response.status_code}, error: {error_status or 'request_rejected'}. "
                        + (speed_error
                           if error_status == "invalid_voice_settings"
                           else "Please select a different ElevenLabs voice.")
                    )
                    return None

                logger.error(
                    f"elevenlabs tts failed with status {response.status_code}"
                )
                continue

            descriptor, temp_path = tempfile.mkstemp(
                prefix=".elevenlabs-tts-",
                suffix=os.path.splitext(voice_file)[1] or ".mp3",
                dir=os.path.dirname(os.path.abspath(voice_file)),
            )
            audio_bytes = 0
            with os.fdopen(descriptor, "wb") as output:
                for chunk in response.iter_content(chunk_size=64 * 1024):
                    if not chunk:
                        continue
                    audio_bytes += len(chunk)
                    if audio_bytes > _ELEVENLABS_TTS_MAX_AUDIO_BYTES:
                        logger.error("ElevenLabs TTS audio exceeds the 50 MB limit")
                        return None
                    output.write(chunk)
            if audio_bytes == 0:
                logger.error("ElevenLabs TTS returned no audio data")
                return None

            tts_audio.validate_remote_tts_audio(temp_path)
            audio_clip = AudioFileClip(temp_path)
            try:
                audio_duration = float(audio_clip.duration)
            finally:
                audio_clip.close()
            if not math.isfinite(audio_duration) or audio_duration <= 0:
                logger.error("ElevenLabs TTS returned audio with invalid duration")
                return None

            os.replace(temp_path, voice_file)
            temp_path = None

            sub_maker = tts_audio.ensure_legacy_submaker_fields(SubMaker())
            logger.success(f"elevenlabs tts succeeded: {voice_file}")
            return tts_audio.populate_legacy_submaker_with_full_text(
                sub_maker=sub_maker,
                text=text,
                audio_duration_seconds=audio_duration,
            )
        except requests.exceptions.ConnectTimeout:
            logger.warning("elevenlabs tts could not connect, retrying")
        except requests.exceptions.RequestException as e:
            logger.error(
                "elevenlabs tts result is unconfirmed after a transport error; "
                f"stop paid retries: {type(e).__name__}"
            )
            return None
        except Exception as e:
            logger.error(f"elevenlabs tts failed: {str(e)}")
            if response is not None and response.status_code == 200:
                # The provider may already have charged for a successful
                # request. Retrying cannot repair a corrupt returned file.
                return None
        finally:
            if temp_path is not None:
                try:
                    os.remove(temp_path)
                except OSError as exc:
                    logger.warning(f"failed to remove ElevenLabs TTS temp file: {exc}")
            if response is not None:
                response.close()

    return None


def synthesize(text, voice_name, voice_rate, voice_file, voice_volume):
    # 格式: elevenlabs:{voice_id}:{name}
    parts = voice_name.split(":")
    if len(parts) >= 2:
        voice_id = parts[1]
        return elevenlabs_tts(text, voice_id, voice_file, voice_rate, voice_volume)
    else:
        logger.error(f"Invalid elevenlabs voice name format: {voice_name}")
        return None
