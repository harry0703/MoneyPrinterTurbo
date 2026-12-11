"""Chatterbox and Kokoro shared OpenAI-compatible speech transport."""

import math
import os
import tempfile
from typing import Union

import requests
from edge_tts import SubMaker
from loguru import logger

from app.config import config
from moviepy.audio.io.AudioFileClip import AudioFileClip
from app.providers.tts import audio as tts_audio
from app.providers.tts.registry import DEFAULT_CHATTERBOX_MODEL, DEFAULT_KOKORO_MODEL
from app.utils.request_logging import trace_http_call


def get_chatterbox_voices() -> list[str]:
    """Return the configured Chatterbox voices.

    Chatterbox is self-hosted, so there is no global voice catalog. Operators
    list the voice names exposed by their server via ``[chatterbox] voices``
    (a TOML array, or a comma-separated string). Each entry is normalised to
    the ``chatterbox:<name>`` format used by the TTS dispatcher.
    """
    voices = config.chatterbox.get("voices", []) or []
    if isinstance(voices, str):
        voices = [v.strip() for v in voices.split(",") if v.strip()]
    result = []
    for v in voices:
        v = str(v).strip()
        if not v:
            continue
        result.append(v if v.startswith("chatterbox:") else f"chatterbox:{v}")
    if not result:
        # keep the dropdown usable even before any voice is configured
        result = ["chatterbox:default-Female"]
    return result


KOKORO_DEFAULT_VOICE = "af_heart"


def normalize_kokoro_voices(entries) -> list[str]:
    """统一手工配置与服务端新旧格式，只接收真实 ID，避免把对象转成音色名。"""
    if isinstance(entries, str):
        entries = entries.split(",")
    if not isinstance(entries, list):
        return []
    result = []
    for entry in entries:
        name = entry.get("id") if isinstance(entry, dict) else entry
        if not isinstance(name, str):
            continue
        name = name.strip().removeprefix("kokoro:").strip()
        if name:
            value = f"kokoro:{name}"
            if value not in result:
                result.append(value)
    return result


def get_kokoro_voices(*, fallback: bool = True) -> list[str] | None:
    """手工音色优先，否则查询服务器；UI 可禁用默认值以识别断线并保留选择。

    旧版服务器返回字符串列表，新版返回包含 id 的对象列表。失败时不在服务层
    缓存会话状态；由 WebUI 保留上次成功目录，避免不同用户/端点互相污染。
    """
    voices = normalize_kokoro_voices(config.kokoro.get("voices"))
    if voices:
        return voices
    voices = None
    configured_url = config.kokoro.get("base_url", "")
    base_url = configured_url.strip().rstrip("/") if isinstance(configured_url, str) else ""
    if base_url:
        try:
            headers = {}
            api_key = config.kokoro.get("api_key", "")
            if api_key is not None and not isinstance(api_key, str):
                raise ValueError("Kokoro API key must be a string")
            if api_key:
                headers["Authorization"] = f"Bearer {api_key}"
            response = trace_http_call(
                "GET", requests.get,
                f"{base_url}/audio/voices", headers=headers, timeout=5,
                allow_redirects=False,
            )
            try:
                if response.status_code == 200:
                    data = response.json()
                    listed = data.get("voices") if isinstance(data, dict) else data
                    if isinstance(listed, list):
                        normalized = normalize_kokoro_voices(listed)
                        if normalized or not listed:
                            voices = normalized
                    if voices is None:
                        logger.warning("kokoro voice list has an invalid structure or no valid IDs")
                else:
                    logger.warning(
                        f"kokoro voices request failed with status {response.status_code}"
                    )
            finally:
                response.close()
        except Exception as e:
            # 不输出 URL/异常正文，避免自托管地址的查询参数或认证信息进入日志。
            logger.warning(f"kokoro voice list unavailable ({type(e).__name__})")
    if voices is not None:
        return voices
    return [f"kokoro:{KOKORO_DEFAULT_VOICE}"] if fallback else None


def _openai_compatible_tts(
    provider: str,
    base_url: str,
    api_key: str,
    model_id: str,
    voice: str,
    text: str,
    voice_rate: float,
    voice_file: str,
) -> Union[SubMaker, None]:
    """Shared transport for self-hosted, OpenAI-compatible ``/audio/speech``
    servers (Chatterbox, Kokoro, ...).

    Writes the returned audio to ``voice_file`` and builds the full-text
    SubMaker: these servers return no word-level timestamps, so set
    ``subtitle_provider = "whisper"`` for tighter subtitle sync.
    """
    url = f"{base_url}/audio/speech"
    headers = {"Content-Type": "application/json"}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"
    payload = {
        "model": model_id,
        "input": text,
        "voice": voice,
        "response_format": "mp3",
        # OpenAI speech API accepts speed 0.25-4.0; MoneyPrinterTurbo's rate is a
        # 1.0-centred multiplier, so it maps directly (clamped to the valid range).
        "speed": max(0.25, min(4.0, float(voice_rate or 1.0))),
    }
    # OpenAI speech 协议没有音量字段；最终混音阶段应用 voice_volume。
    # speed 仅调节语速，不能作为音量参数使用。

    for i in range(3):
        temporary_audio = None
        response_accepted = False
        try:
            logger.info(f"start {provider} tts, voice: {voice}, try: {i + 1}")
            tts_audio.ensure_file_path_exists(voice_file)

            response = trace_http_call(
                "POST", requests.post, url, json=payload, headers=headers, allow_redirects=False, timeout=120)
            if 300 <= response.status_code < 400:
                # Redirecting a speech POST may replay a billed synthesis or
                # forward its input/credentials. Do not follow or resubmit it.
                logger.error("TTS endpoint returned a redirect; stop speech retries")
                return None
            if response.status_code != 200:
                logger.error(
                    f"{provider} tts failed with status {response.status_code}"
                )
                continue

            response_accepted = True
            if not response.content:
                raise ValueError(f"{provider} returned empty audio")

            # 先写入同目录临时文件并真实解码，成功后才替换目标。失败不能破坏
            # 已有试听/配音；先关闭文件再解码和替换，兼容 Windows 文件占用规则。
            with tempfile.NamedTemporaryFile(
                dir=os.path.dirname(os.path.abspath(voice_file)),
                suffix=".mp3", delete=False,
            ) as f:
                temporary_audio = f.name
                f.write(response.content)

            tts_audio.validate_remote_tts_audio(temporary_audio)
            audio_clip = AudioFileClip(temporary_audio)
            try:
                audio_duration = audio_clip.duration
            finally:
                audio_clip.close()
            if not math.isfinite(audio_duration) or audio_duration <= 0:
                raise ValueError(f"{provider} returned an invalid audio duration")

            sub_maker = tts_audio.ensure_legacy_submaker_fields(SubMaker())
            os.replace(temporary_audio, voice_file)
            logger.success(f"{provider} tts succeeded: {voice_file}")
            return tts_audio.populate_legacy_submaker_with_full_text(
                sub_maker=sub_maker,
                text=text,
                audio_duration_seconds=audio_duration,
            )
        except requests.exceptions.ConnectTimeout:
            # No connection was established; retrying cannot replay synthesis.
            logger.warning(f"{provider} tts could not connect, retrying")
        except requests.exceptions.RequestException as exc:
            # A lost response can follow successful remote synthesis. Keep the
            # same acceptance boundary as hosted speech providers: do not POST
            # again when the first request's outcome is unknown.
            logger.error(
                f"{provider} tts result is unconfirmed after a transport error; "
                f"stop speech retries: {type(exc).__name__}"
            )
            return None
        except Exception as e:
            logger.error(f"{provider} tts failed: {str(e)}")
            if response_accepted:
                # Retrying local processing cannot recover this accepted response
                # and would submit another synthesis request.
                return None
        finally:
            if temporary_audio and os.path.exists(temporary_audio):
                try:
                    os.unlink(temporary_audio)
                except OSError as exc:
                    # 清理失败仍保持 TTS 的失败返回约定，不用次要异常掩盖原始原因。
                    logger.warning(f"could not remove temporary {provider} audio: {exc}")

    return None


def chatterbox_tts(
    text: str,
    voice: str,
    voice_file: str,
    voice_rate: float = 1.0,
    voice_volume: float = 1.0,
    model_id: str = "",
) -> Union[SubMaker, None]:
    """Generate speech with a self-hosted Chatterbox TTS server.

    Chatterbox (Resemble AI, MIT) is an open-source, locally hosted TTS model
    with zero-shot voice cloning — a self-hostable alternative to ElevenLabs.
    This talks to an OpenAI-compatible ``/audio/speech`` endpoint, so it works
    with the common community servers (e.g. devnen/Chatterbox-TTS-Server,
    travisvn/chatterbox-tts-api). Configure ``[chatterbox] base_url`` (and an
    optional ``api_key``).

    Like ElevenLabs, Chatterbox does not return word-level timestamps, so the
    subtitle path falls back to the full-text SubMaker. For tighter subtitle
    sync set ``subtitle_provider = "whisper"``.
    """
    text = (text or "").strip()
    if not text:
        logger.error("Chatterbox TTS text is empty")
        return None

    base_url = (config.chatterbox.get("base_url", "") or "").strip().rstrip("/")
    if not base_url:
        logger.error(
            "Chatterbox base_url is not set, please configure [chatterbox] base_url in config.toml"
        )
        return None

    api_key = config.chatterbox.get("api_key", "")
    if not model_id:
        model_id = config.chatterbox.get("model_id", DEFAULT_CHATTERBOX_MODEL) or DEFAULT_CHATTERBOX_MODEL

    return _openai_compatible_tts(
        "chatterbox", base_url, api_key, model_id, voice, text, voice_rate, voice_file
    )


def kokoro_tts(
    text: str,
    voice: str,
    voice_file: str,
    voice_rate: float = 1.0,
    voice_volume: float = 1.0,
    model_id: str = "",
) -> Union[SubMaker, None]:
    """Generate speech with a self-hosted Kokoro TTS server.

    Kokoro (hexgrad/Kokoro-82M, Apache-2.0 code and weights) is a small open
    TTS model that runs well on CPU — a free, offline alternative to the
    cloud voices. This talks to an OpenAI-compatible ``/audio/speech``
    endpoint, so it works with the common servers (e.g. remsky/Kokoro-FastAPI
    on port 8880). Configure ``[kokoro] base_url`` (ending in ``/v1``) and an
    optional ``api_key``.

    Voice names are Kokoro's presets (``af_heart``, ``bf_emma``, ``hf_alpha``,
    ...); their first letter is the language (a/b English, e Spanish, f French,
    h Hindi, i Italian, p Portuguese, j Japanese, z Chinese), so pick a voice
    that matches the script's language.

    Like Chatterbox, the OpenAI speech contract returns no word-level
    timestamps, so the subtitle path falls back to the full-text SubMaker.
    For tighter subtitle sync set ``subtitle_provider = "whisper"``.
    """
    text = (text or "").strip()
    if not text:
        logger.error("Kokoro TTS text is empty")
        return None
    # 纯标点/表情没有可发音文字；真实服务可能以 HTTP 200 返回空 MP3，
    # 提前终止可避免无效请求及 MoviePy 在解码空文件时的底层异常。
    if not any(character.isalnum() for character in text):
        logger.error("Kokoro TTS text contains no speakable characters")
        return None
    base_url = (config.kokoro.get("base_url", "") or "").strip().rstrip("/")
    if not base_url:
        logger.error(
            "Kokoro base_url is not set, please configure [kokoro] base_url in config.toml"
        )
        return None
    api_key = config.kokoro.get("api_key", "")
    if not model_id:
        model_id = config.kokoro.get("model_id", DEFAULT_KOKORO_MODEL) or DEFAULT_KOKORO_MODEL
    return _openai_compatible_tts(
        "kokoro", base_url, api_key, model_id, voice, text, voice_rate, voice_file
    )


def synthesize_chatterbox(text, voice_name, voice_rate, voice_file, voice_volume):
    # 格式: chatterbox:<voice>，voice 可带显示用的 -Female/-Male 后缀
    parts = voice_name.split(":", 1)
    if len(parts) >= 2 and parts[1].strip():
        chatterbox_voice = parts[1].strip()
        if chatterbox_voice.endswith(("-Female", "-Male")):
            chatterbox_voice = chatterbox_voice.rsplit("-", 1)[0]
        return chatterbox_tts(
            text, chatterbox_voice, voice_file, voice_rate, voice_volume
        )
    else:
        logger.error(f"Invalid chatterbox voice name format: {voice_name}")
        return None


def synthesize_kokoro(text, voice_name, voice_rate, voice_file, voice_volume):
    # 格式: kokoro:<voice>，voice 可带显示用的 -Female/-Male 后缀
    parts = voice_name.split(":", 1)
    if len(parts) >= 2 and parts[1].strip():
        kokoro_voice = parts[1].strip()
        if kokoro_voice.endswith(("-Female", "-Male")):
            kokoro_voice = kokoro_voice.rsplit("-", 1)[0]
        return kokoro_tts(
            text, kokoro_voice, voice_file, voice_rate, voice_volume
        )
    else:
        logger.error(f"Invalid kokoro voice name format: {voice_name}")
        return None
