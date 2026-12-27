"""MiniMax speech synthesis, credentials and voice catalog."""

import io
import math
import os
import tempfile
from typing import Union
from urllib.parse import urlparse

import requests
from edge_tts import SubMaker
from loguru import logger

from app.config import config
from moviepy.audio.io.AudioFileClip import AudioFileClip
from app.providers.tts import audio as tts_audio
from app.providers.tts.registry import (
    MINIMAX_TTS_DEFAULT_MODEL,
    MINIMAX_TTS_MODELS,
    resolve_fallback_credential,
)
from app.utils.request_logging import trace_http_call


MINIMAX_TTS_GLOBAL_URL = "https://api.minimax.io/v1/t2a_v2"
MINIMAX_TTS_CN_URL = "https://api.minimaxi.com/v1/t2a_v2"
MINIMAX_TTS_DEFAULT_VOICE = "English_expressive_narrator"


_MINIMAX_TTS_MAX_AUDIO_HEX_CHARS = 100 * 1024 * 1024


def get_minimax_voices(voice_id: str | None = None) -> list[str]:
    """返回当前配置的 MiniMax 音色，供统一的 TTS 调度格式使用。"""
    voice_id = str(
        voice_id
        or config.minimax_tts.get("voice_id", MINIMAX_TTS_DEFAULT_VOICE)
        or MINIMAX_TTS_DEFAULT_VOICE
    ).strip()
    return [f"minimax:{voice_id}"]


def _resolve_minimax_tts_url(configured_url: str) -> str:
    configured_url = (configured_url or "").strip().rstrip("/")
    if not configured_url:
        return MINIMAX_TTS_GLOBAL_URL
    if configured_url in {MINIMAX_TTS_GLOBAL_URL, MINIMAX_TTS_CN_URL}:
        return configured_url
    if configured_url.endswith("/v1"):
        return f"{configured_url}/t2a_v2"
    return configured_url


def get_minimax_tts_api_key() -> str:
    """返回 MiniMax TTS 的有效密钥，专用配置优先于 LLM 共享配置。"""
    return resolve_fallback_credential(
        "minimax-tts", {"minimax_tts": config.minimax_tts, "app": config.app}, os.environ
    )


def _infer_minimax_tts_url(base_url: str) -> str:
    """根据 MiniMax LLM 地址推断同区域的 TTS 地址，无法识别时返回空值。"""
    normalized_url = str(base_url or "").strip()
    if not normalized_url:
        return ""

    parse_target = normalized_url if "://" in normalized_url else f"//{normalized_url}"
    host = (urlparse(parse_target).hostname or "").lower()
    if host == "minimaxi.com" or host.endswith(".minimaxi.com"):
        return MINIMAX_TTS_CN_URL
    if host == "minimax.io" or host.endswith(".minimax.io"):
        return MINIMAX_TTS_GLOBAL_URL
    return ""


def get_minimax_tts_endpoint(*, tts_settings=None, app_settings=None) -> str:
    """
    返回与当前有效密钥匹配的 MiniMax TTS 地址。

    独立配置 TTS Key 时尊重用户选择的 TTS 地址；复用 MiniMax LLM Key 时，
    优先跟随 LLM Base URL 的区域，避免中国站 Key 被发送到国际站而返回 401。
    """
    tts_settings = config.minimax_tts if tts_settings is None else tts_settings
    app_settings = config.app if app_settings is None else app_settings
    dedicated_key = str(tts_settings.get("api_key", "") or "").strip()
    if not dedicated_key:
        inferred_url = _infer_minimax_tts_url(app_settings.get("minimax_base_url", ""))
        if inferred_url:
            return inferred_url
    return _resolve_minimax_tts_url(tts_settings.get("base_url", ""))


def get_minimax_voice_catalog(
    api_key: str = "",
    endpoint: str = "",
    voice_type: str = "all",
) -> list[dict[str, str]]:
    """
    查询当前 MiniMax 账号可用的系统、克隆和生成音色。

    返回值统一为 voice_id、voice_name、voice_type 三个字段，调用方无需了解
    MiniMax 按音色来源拆分数组的响应结构。查询失败时抛出异常，让 WebUI、
    API 或 CLI 可以按各自交互方式展示明确错误，而不是静默返回空列表。
    """
    if voice_type not in {"system", "voice_cloning", "voice_generation", "all"}:
        raise ValueError(f"Unsupported MiniMax voice type: {voice_type}")

    if api_key is not None and not isinstance(api_key, str):
        raise ValueError("MiniMax TTS API key must be a string")
    effective_api_key = (api_key or "").strip() or get_minimax_tts_api_key()
    if not effective_api_key:
        raise ValueError("MiniMax TTS API key is not set")

    tts_endpoint = (
        _resolve_minimax_tts_url(endpoint)
        if endpoint
        else get_minimax_tts_endpoint()
    )
    voice_endpoint = (
        f"{tts_endpoint[:-len('/t2a_v2')]}/get_voice"
        if tts_endpoint.endswith("/t2a_v2")
        else f"{tts_endpoint.rstrip('/')}/get_voice"
    )
    try:
        response = trace_http_call(
            "POST", requests.post,
            voice_endpoint,
            json={"voice_type": voice_type},
            headers={
                "Authorization": f"Bearer {effective_api_key}",
                "Content-Type": "application/json",
            },
            timeout=30,
            allow_redirects=False,
        )
    except requests.RequestException as exc:
        raise RuntimeError(
            f"MiniMax get_voice request failed ({type(exc).__name__})"
        ) from None

    try:
        if response.status_code != 200:
            raise RuntimeError(
                f"MiniMax get_voice failed with HTTP status {response.status_code}"
            )
        try:
            body = response.json()
        except ValueError as exc:
            raise RuntimeError("MiniMax get_voice returned invalid JSON") from exc
    finally:
        response.close()

    if not isinstance(body, dict) or not isinstance(body.get("base_resp"), dict):
        raise RuntimeError("MiniMax get_voice returned an invalid response envelope")
    base_resp = body["base_resp"]
    status_code = base_resp.get("status_code")
    if type(status_code) not in {int, str} or status_code not in (0, "0"):
        status_message = base_resp.get("status_msg")
        if not isinstance(status_message, str):
            status_message = "unknown error"
        status_message = status_message.replace(effective_api_key, "[redacted]")[:200]
        raise RuntimeError(f"MiniMax get_voice failed: {status_message}")

    catalog = []
    seen_voice_ids = set()
    received_entries = False
    response_groups = (
        ("system", "system_voice"),
        ("voice_cloning", "voice_cloning"),
        ("voice_generation", "voice_generation"),
    )
    for normalized_type, response_key in response_groups:
        entries = body.get(response_key)
        if entries is None:
            continue
        if not isinstance(entries, list):
            raise RuntimeError(f"MiniMax get_voice returned an invalid {response_key} list")
        received_entries = received_entries or bool(entries)
        for item in entries:
            if not isinstance(item, dict):
                continue
            identity = item.get("voice_id")
            if not isinstance(identity, str):
                continue
            voice_id = identity.strip()
            if not voice_id or voice_id in seen_voice_ids:
                continue
            seen_voice_ids.add(voice_id)
            name = item.get("voice_name")
            catalog.append(
                {
                    "voice_id": voice_id,
                    "voice_name": (name.strip() if isinstance(name, str) else "") or voice_id,
                    "voice_type": normalized_type,
                }
            )

    if received_entries and not catalog:
        raise RuntimeError("MiniMax get_voice returned no valid voice IDs")

    logger.info(f"loaded MiniMax voices: count={len(catalog)}, type={voice_type}")
    return catalog


def _write_validated_minimax_audio(audio_bytes: bytes, voice_file: str) -> float:
    """
    将 MiniMax 音频原子写入目标路径，并返回时长。

    远端返回成功状态不代表音频一定完整。先在同目录临时文件中验证，再使用
    os.replace 原子替换，可以避免解码失败或 MoviePy 无法读取时留下半成品。
    """
    tts_audio.ensure_file_path_exists(voice_file)
    output_dir = os.path.dirname(os.path.abspath(voice_file))
    output_suffix = os.path.splitext(voice_file)[1] or ".mp3"
    temp_fd, temp_path = tempfile.mkstemp(
        prefix=".minimax-tts-", suffix=output_suffix, dir=output_dir
    )
    os.close(temp_fd)

    try:
        with open(temp_path, "wb") as output:
            output.write(audio_bytes)

        tts_audio.validate_remote_tts_audio(temp_path)
        # MiniMax's configured response container can differ from the caller's
        # artifact extension (the task pipeline normally requests audio.mp3).
        # Keep matching payloads byte-identical; transcode supported mismatches
        # before publication so MIME/extension consumers see the promised codec.
        source_format = (
            "wav" if audio_bytes[:4] == b"RIFF" and audio_bytes[8:12] == b"WAVE"
            else "flac" if audio_bytes.startswith(b"fLaC")
            else "mp3" if audio_bytes.startswith(b"ID3") or (
                len(audio_bytes) >= 2 and audio_bytes[0] == 0xFF
                and audio_bytes[1] & 0xE0 == 0xE0
            )
            else None
        )
        output_format = output_suffix.lstrip(".").lower()
        if source_format and output_format in {"mp3", "wav", "flac"} and source_format != output_format:
            from pydub import AudioSegment

            tts_audio.configure_pydub_ffmpeg(AudioSegment)
            segment = AudioSegment.from_file(io.BytesIO(audio_bytes), format=source_format)
            exported = segment.export(temp_path, format=output_format)
            if exported is not None:
                exported.close()
            tts_audio.validate_remote_tts_audio(temp_path)
        audio_clip = AudioFileClip(temp_path)
        try:
            audio_duration = float(audio_clip.duration)
        finally:
            audio_clip.close()

        if not math.isfinite(audio_duration) or audio_duration <= 0:
            raise ValueError("MiniMax TTS returned audio with an invalid duration")

        os.replace(temp_path, voice_file)
        return audio_duration
    finally:
        if os.path.exists(temp_path):
            os.remove(temp_path)


def minimax_tts(text: str, voice_id: str, voice_rate: float, voice_file: str, voice_volume: float = 1.0) -> Union[SubMaker, None]:
    """Generate speech with the synchronous MiniMax T2A HTTP API."""
    text, voice_id = (text or "").strip(), (voice_id or "").strip()
    if not text or not voice_id:
        logger.error("MiniMax TTS requires text and a voice ID")
        return None
    settings = config.minimax_tts
    api_key = get_minimax_tts_api_key()
    if not api_key:
        logger.error("MiniMax TTS API key is not set")
        return None
    url = get_minimax_tts_endpoint()
    model = str(settings.get("model_id", MINIMAX_TTS_DEFAULT_MODEL) or MINIMAX_TTS_DEFAULT_MODEL).strip()
    if model not in MINIMAX_TTS_MODELS:
        logger.error(f"Unsupported MiniMax TTS model: {model}")
        return None
    try:
        speed = max(0.5, min(2.0, float(voice_rate or 1.0)))
        volume = max(0.0, min(10.0, float(voice_volume or 1.0)))
        pitch = max(-12, min(12, int(settings.get("pitch", 0) or 0)))
        sample_rate = int(settings.get("sample_rate", 32000) or 32000)
        bitrate = int(settings.get("bitrate", 128000) or 128000)
        channel = int(settings.get("channel", 1) or 1)
    except (TypeError, ValueError) as exc:
        logger.error(f"Invalid MiniMax TTS audio setting: {str(exc)}")
        return None
    audio_format = str(settings.get("audio_format", "mp3") or "mp3").strip()
    if audio_format not in {"mp3", "wav", "flac"}:
        logger.error(f"Unsupported MiniMax TTS audio format: {audio_format}; choose mp3, wav, or flac")
        return None
    payload = {
        "model": model, "text": text, "stream": False, "language_boost": "auto", "output_format": "hex",
        "voice_setting": {"voice_id": voice_id, "speed": speed, "vol": volume, "pitch": pitch},
        "audio_setting": {"sample_rate": sample_rate, "bitrate": bitrate, "format": audio_format, "channel": channel},
    }
    headers = {"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"}
    for attempt in range(3):
        received_success = False
        try:
            logger.info(f"start MiniMax TTS, model: {model}, voice: {voice_id}, try: {attempt + 1}")
            response = trace_http_call(
                "POST", requests.post, url, json=payload, headers=headers, allow_redirects=False, timeout=120)
            if 300 <= response.status_code < 400:
                # Redirecting a speech POST may replay a billed synthesis or
                # forward its input/credentials. Do not follow or resubmit it.
                logger.error("TTS endpoint returned a redirect; stop speech retries")
                return None
            if response.status_code != 200:
                logger.error(f"MiniMax TTS failed with status {response.status_code}")
                continue
            received_success = True
            body = response.json()
            data = body.get("data") or {}
            base_resp = body.get("base_resp") or {}
            status_code = base_resp.get("status_code")
            if not isinstance(status_code, int) or isinstance(status_code, bool):
                logger.error("MiniMax returned an unknown acceptance status; stop paid retries")
                return None
            if status_code != 0:
                logger.error(f"MiniMax TTS returned an unsuccessful response: status_code={status_code}")
                continue
            if data.get("status") != 2:
                logger.error("MiniMax accepted the request but returned incomplete audio")
                return None
            audio_hex = data.get("audio")
            if not isinstance(audio_hex, str) or not audio_hex:
                logger.error("MiniMax TTS returned empty audio data")
                return None
            if len(audio_hex) > _MINIMAX_TTS_MAX_AUDIO_HEX_CHARS:
                logger.error("MiniMax TTS returned audio data exceeding the supported size")
                return None
            audio_duration = _write_validated_minimax_audio(bytes.fromhex(audio_hex), voice_file)
            logger.success(f"MiniMax TTS succeeded: {voice_file}")
            return tts_audio.populate_legacy_submaker_with_full_text(
                tts_audio.ensure_legacy_submaker_fields(SubMaker()), text, audio_duration
            )
        except requests.exceptions.ConnectTimeout:
            logger.warning("MiniMax TTS could not connect, retrying")
        except requests.exceptions.RequestException as exc:
            logger.error(
                "MiniMax TTS result is unconfirmed after a transport error; "
                f"stop paid retries: {type(exc).__name__}"
            )
            return None
        except (OSError, ValueError, TypeError, AttributeError) as exc:
            logger.error(f"MiniMax TTS failed: {str(exc)}")
            if received_success:
                # The request may already be billed, even if JSON/audio parsing
                # or local file publication failed. Never regenerate it here.
                return None
    return None


def synthesize(text, voice_name, voice_rate, voice_file, voice_volume):
    voice_id = voice_name.split(":", 1)[1].strip()
    if voice_id:
        return minimax_tts(text, voice_id, voice_rate, voice_file, voice_volume)
    logger.error(f"Invalid MiniMax voice name format: {voice_name}")
    return None
