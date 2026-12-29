"""Local narration duration estimates and pre-render voice rate."""

import math
import re
import unicodedata

import streamlit as st

from app.config import config
from app.services import voice
from app.utils import utils
from webui.core.widgets import localized_widget_key


def effective_voice_rate_before_audio_panel():
    """视频面板位于音频面板之前，需从现有控件状态或配置读取当前语速。"""
    raw_rate = st.session_state.get(
        localized_widget_key("voice_rate_select"),
        config.ui.get("voice_rate", 1.0),
    )
    try:
        rate = float(raw_rate)
    except (TypeError, ValueError, OverflowError):
        return 1.0
    return rate if math.isfinite(rate) and rate > 0 else 1.0


def estimate_voiceover_duration_range(
    text: str, voice_rate: float, voice_name: str = ""
) -> tuple[float, float] | None:
    """
    在本地估算完整配音时长，返回保守的上下界秒数。

    该估算只用于帮助用户在调用付费 TTS 前判断文案量级，不参与任务执行。
    中文、日文和韩文按字符速度估算，其它使用空格分词的语言按单词速度估算，
    再计入常见标点停顿。不同 Provider、音色和语气会造成实际偏差，因此界面
    必须展示区间而不是伪精确的单一结果。
    """
    normalized_text = re.sub(
        r"\s+", " ", utils.remove_pause_tags(str(text or ""))
    ).strip()
    if not normalized_text:
        return None

    # Compose Hangul jamo so each syllable counts once in the range below.
    normalized_text = unicodedata.normalize("NFC", normalized_text)
    script_chars = re.findall(
        r"[\u3400-\u4dbf\u4e00-\u9fff\u3040-\u30ff\uac00-\ud7af]",
        normalized_text,
    )
    remaining_text = re.sub(
        r"[\u3400-\u4dbf\u4e00-\u9fff\u3040-\u30ff\uac00-\ud7af]",
        " ",
        normalized_text,
    )
    # \w leaves out vowel signs, so "हिन्दी" was three words. These ranges have the signs of
    # Hebrew, Arabic and the Indic scripts, and the accents of decomposed Latin letters.
    words = re.findall(
        r"\w[\w\u0300-\u036f\u0591-\u06ff\u0900-\u0dff]*"
        r"(?:[-'’]\w[\w\u0300-\u036f\u0591-\u06ff\u0900-\u0dff]*)*",
        remaining_text,
    )
    punctuation_count = len(re.findall(r"[,，.。!?！？;；:：]", normalized_text))

    # 4.2 字/秒和 2.6 词/秒接近日常解说语速；标点按 0.12 秒加入轻微停顿。
    # voice_rate 只作为估算修正项。部分生成式 TTS 不严格执行倍率，所以最终
    # 仍保留 ±15% 区间，避免让用户误以为该值等同于服务端真实结果。
    base_seconds = len(script_chars) / 4.2 + len(words) / 2.6 + punctuation_count * 0.12
    if base_seconds <= 0:
        return None

    normalized_rate = max(float(voice_rate or 1.0), 0.1)
    estimated_seconds = base_seconds / normalized_rate
    # 只有 Edge TTS 按停顿标签插入静音；时长固定，不随语速或误差区间缩放。
    pause_seconds = 0.0
    if voice.is_azure_v1_voice(voice_name):
        pause_seconds = sum(
            value
            for kind, value in utils.parse_script_with_pauses(str(text))
            if kind == "pause"
        )
    return (
        round(max(estimated_seconds * 0.85, 1.0) + pause_seconds, 1),
        round(max(estimated_seconds * 1.15, 1.0) + pause_seconds, 1),
    )
