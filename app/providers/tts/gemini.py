"""Gemini speech synthesis and official voice style metadata."""

import io
import os
import tempfile
from typing import Union

from edge_tts import SubMaker
from loguru import logger

from app.config import config
from app.providers.tts import audio as tts_audio
from app.providers.tts.registry import GEMINI_TTS_MODEL, qualified_provider_id


GEMINI_TTS_VOICES = (
    ("Zephyr", "Bright"),
    ("Puck", "Upbeat"),
    ("Charon", "Informative"),
    ("Kore", "Firm"),
    ("Fenrir", "Excitable"),
    ("Leda", "Youthful"),
    ("Orus", "Firm"),
    ("Aoede", "Breezy"),
    ("Callirrhoe", "Easy-going"),
    ("Autonoe", "Bright"),
    ("Enceladus", "Breathy"),
    ("Iapetus", "Clear"),
    ("Umbriel", "Easy-going"),
    ("Algieba", "Smooth"),
    ("Despina", "Smooth"),
    ("Erinome", "Clear"),
    ("Algenib", "Gravelly"),
    ("Rasalgethi", "Informative"),
    ("Laomedeia", "Upbeat"),
    ("Achernar", "Soft"),
    ("Alnilam", "Firm"),
    ("Schedar", "Even"),
    ("Gacrux", "Mature"),
    ("Pulcherrima", "Forward"),
    ("Achird", "Friendly"),
    ("Zubenelgenubi", "Casual"),
    ("Vindemiatrix", "Gentle"),
    ("Sadachbia", "Lively"),
    ("Sadaltager", "Knowledgeable"),
    ("Sulafat", "Warm"),
)


def get_gemini_voices() -> list[str]:
    """
    获取 Gemini TTS 官方预置音色列表。

    Google 没有为这些音色发布性别元数据，因此下拉框使用官方风格描述，
    避免把推测的性别写进持久化 voice id。音色目录来源：
    https://ai.google.dev/gemini-api/docs/speech-generation#voice-options

    Returns:
        声音列表，格式为 ["gemini:Zephyr-Bright", "gemini:Puck-Upbeat", ...]
    """
    return [f"gemini:{voice}-{style}" for voice, style in GEMINI_TTS_VOICES]


def parse_gemini_voice_name(voice_name: str | None) -> str:
    """从新旧 Gemini 下拉框值中提取 Google API 使用的预置音色名称。"""
    if qualified_provider_id(voice_name) != "gemini-tts":
        return ""
    return (voice_name or "").split(":", 1)[1].split("-", 1)[0].strip()


def _decode_gemini_tts_audio(audio_bytes: bytes):
    from pydub import AudioSegment

    audio_buffer = io.BytesIO(audio_bytes)
    # Gemini 3.8 returns a WAV container for unary requests. Older responses
    # may still arrive as headerless 24 kHz PCM.
    if audio_bytes[:4] == b"RIFF" and audio_bytes[8:12] == b"WAVE":
        return AudioSegment.from_file(audio_buffer, format="wav")
    return AudioSegment.from_file(
        audio_buffer, format="raw", frame_rate=24000, channels=1, sample_width=2
    )


def gemini_tts(
    text: str,
    voice_name: str,
    voice_rate: float,
    voice_file: str,
    voice_volume: float = 1.0,
) -> Union[SubMaker, None]:
    """
    使用Google Gemini TTS生成语音

    Args:
        text: 要转换的文本
        voice_name: 语音名称，如 "Zephyr", "Puck" 等
        voice_rate: 语音速率（当前未使用）
        voice_file: 输出音频文件路径
        voice_volume: 音频音量（当前未使用）

    Returns:
        SubMaker对象或None
    """
    import base64
    from pydub import AudioSegment
    from google import genai
    from google.genai import types
    tts_audio.configure_pydub_ffmpeg(AudioSegment)

    temporary_audio = None
    try:
        api_key = config.app.get("gemini_api_key", "")
        if not api_key:
            logger.error("Gemini API key is not set")
            return None

        logger.info(f"start, voice name: {voice_name}, try: 1")

        generation_config = types.GenerateContentConfig(
            response_modalities=["AUDIO"],
            speech_config=types.SpeechConfig(
                voice_config=types.VoiceConfig(
                    prebuilt_voice_config=types.PrebuiltVoiceConfig(
                        voice_name=voice_name
                    )
                )
            ),
        )

        # Gemini 3.8 TTS requires v1beta. Close the SDK client after the request.
        with genai.Client(
            api_key=api_key, http_options=types.HttpOptions(api_version="v1beta")
        ) as client:
            response = client.models.generate_content(
                model=GEMINI_TTS_MODEL,
                contents=text,
                config=generation_config,
            )

        # A blocked prompt can have no candidates; a stopped candidate can
        # have no content or parts. All are empty-audio responses, not decoder
        # errors. Preserve the provider's reason without logging its text.
        candidate = response.candidates[0] if response.candidates else None
        content = getattr(candidate, "content", None)
        audio_data = None
        for part in getattr(content, "parts", None) or []:
            if hasattr(part, 'inline_data') and part.inline_data:
                audio_data = part.inline_data.data
                break

        if not audio_data:
            feedback = getattr(response, "prompt_feedback", None)
            logger.error(
                "No audio data received from Gemini TTS: "
                "finish_reason={}, prompt_block_reason={}",
                getattr(candidate, "finish_reason", None),
                getattr(feedback, "block_reason", None),
            )
            return None

        # 音频数据已经是原始字节，不需要base64解码
        if isinstance(audio_data, str):
            # 如果是字符串，则需要base64解码
            audio_bytes = base64.b64decode(audio_data)
        else:
            # 如果已经是字节，直接使用
            audio_bytes = audio_data

        try:
            audio_segment = _decode_gemini_tts_audio(audio_bytes)
        except Exception as e:
            logger.error(f"Failed to decode Gemini TTS audio: {e}")
            return None

        # API、CLI 或测试可以直接把尚不存在的嵌套目录作为输出位置。这里在
        # 真正写文件前统一创建父目录，避免一次成功的 Gemini 请求最后因为
        # 本地路径不存在而丢失结果，也让该 provider 与其他 TTS 实现行为一致。
        tts_audio.ensure_file_path_exists(voice_file)

        # pydub 会返回打开的输出文件对象。批量生成时若不主动关闭，文件描述符
        # 会持续累积，并在 Windows 上增加后续覆盖或删除音频文件失败的概率。
        if len(audio_segment) <= 0:
            raise ValueError("Gemini returned empty audio")
        temp_fd, temporary_audio = tempfile.mkstemp(
            prefix=".gemini-tts-", suffix=".mp3",
            dir=os.path.dirname(os.path.abspath(voice_file)),
        )
        os.close(temp_fd)
        exported_audio = audio_segment.export(temporary_audio, format="mp3")
        exported_audio.close()

        # Gemini 拿不到 edge_tts 那种逐词边界事件，因此这里退回到
        # 项目原有的 `subs/offset` 兼容结构，至少保证后续字幕与时长
        # 计算链路可继续工作。
        sub_maker = tts_audio.ensure_legacy_submaker_fields(SubMaker())
        audio_duration = len(audio_segment) / 1000.0  # 转换为秒
        sub_maker = tts_audio.populate_legacy_submaker_with_full_text(
            sub_maker=sub_maker,
            text=text,
            audio_duration_seconds=audio_duration,
        )
        os.replace(temporary_audio, voice_file)
        logger.info(f"completed, output file: {voice_file}")
        return sub_maker

    except ImportError as e:
        logger.error(f"Missing required package for Gemini TTS: {str(e)}. Please install: pip install pydub")
        return None
    except Exception as e:
        logger.error(f"Gemini TTS failed, error: {str(e)}")
        return None

    finally:
        if temporary_audio and os.path.exists(temporary_audio):
            try:
                os.unlink(temporary_audio)
            except OSError as cleanup_error:
                logger.warning(f"could not remove Gemini staging audio: {cleanup_error}")


def synthesize(text, voice_name, voice_rate, voice_file, voice_volume):
    # 从voice_name中提取声音名称
    # 格式: gemini:voice-Style；也继续兼容旧的 gemini:voice-Gender。
    voice = parse_gemini_voice_name(voice_name)
    if voice:
        tts_audio.warn_ignored_voice_rate("Gemini TTS", voice_rate)
        return gemini_tts(text, voice, voice_rate, voice_file, voice_volume)
    else:
        logger.error(f"Invalid gemini voice name format: {voice_name}")
        return None
