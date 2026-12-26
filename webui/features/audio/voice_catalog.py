"""Session-owned cache policy for remote voice directories."""


import os
import time

import streamlit as st
from loguru import logger

from app.config import config
from app.providers.tts import aniwaffle, minimax, self_hosted
from app.providers.tts.registry import resolve_fallback_credential
from app.services import voice
from webui.core.settings import credential_signature


def refresh_voice_catalog(previous, load, *, force=False):
    """Replace on complete success (including empty); retain on failure."""
    if isinstance(previous, dict) and not force:
        return previous
    last_voices = previous.get("voices", ()) if isinstance(previous, dict) else ()
    voices = load()
    return {
        "voices": tuple(last_voices if voices is None else voices),
        "unavailable": voices is None,
    }


def get_kokoro_voice_options(saved_voice_name: str, *, tr) -> list[str]:
    """会话内短缓存远端目录，断线时保留上次选择，不把故障当成用户改音色。"""
    configured_voices = self_hosted.normalize_kokoro_voices(config.kokoro.get("voices"))
    if configured_voices:
        st.session_state.pop("kokoro_voice_catalog", None)
        return configured_voices

    # 仅保留当前服务的一条缓存。更换端点/凭据立即重查，缓存不保存明文 Key；
    # 30 秒内的其他 UI 操作不重复阻塞 5 秒等待一个已知离线的服务。
    configured_url = config.kokoro.get("base_url")
    signature = (
        configured_url.strip().rstrip("/") if isinstance(configured_url, str) else "",
        credential_signature(config.kokoro.get("api_key", "")),
    )
    catalog = st.session_state.get("kokoro_voice_catalog", {})
    if catalog.get("signature") != signature:
        catalog = {"signature": signature, "voices": [], "checked_at": None}
    now = time.monotonic()
    if catalog["checked_at"] is None or now - catalog["checked_at"] >= 30:
        fetched = self_hosted.get_kokoro_voices(fallback=False)
        catalog.update(checked_at=now, available=fetched is not None)
        if fetched is not None:
            catalog["voices"] = fetched
        st.session_state["kokoro_voice_catalog"] = catalog

    options = list(catalog["voices"])
    if not catalog["available"]:
        st.warning(tr("Kokoro Voices Unavailable"))
        # 首次打开时可能没有缓存，仍保留配置文件中的真实选择；恢复连接后
        # 只有成功返回的新目录才能判定某个旧音色确实已被服务器删除。
        if voice.is_kokoro_voice(saved_voice_name) and saved_voice_name not in options:
            options.insert(0, saved_voice_name)
    if catalog["available"]:
        return options
    return options or [f"kokoro:{self_hosted.KOKORO_DEFAULT_VOICE}"]


def get_aniwaffle_voice_options(saved_voice_name: str, *, tr) -> tuple[list[str], str]:
    """The workspace's voices, read once per key and session, and the saved one among them."""
    api_key = resolve_fallback_credential(
        "aniwaffle", {"aniwaffle": config.snapshot_config_with_pending(config.aniwaffle)}, os.environ
    )
    refresh = st.button(
        tr("Refresh Voice Catalog"), key="refresh_aniwaffle_voice_catalog",
        icon=":material/refresh:", disabled=not api_key,
    )
    if not api_key:
        return [], saved_voice_name
    cache_key = f"aniwaffle_voices_{credential_signature(api_key)}"
    catalog = refresh_voice_catalog(
        st.session_state.get(cache_key),
        lambda: aniwaffle.get_aniwaffle_voices(api_key),
        force=refresh,
    )
    st.session_state[cache_key] = catalog
    options = list(catalog["voices"])
    # The ID identifies the selection. Its name may be missing or have changed.
    saved_id = aniwaffle.aniwaffle_voice_id(saved_voice_name)
    current = next((value for value in options if aniwaffle.aniwaffle_voice_id(value) == saved_id), "")
    if catalog["unavailable"]:
        st.warning(tr("Aniwaffle Voices Unavailable"))
        if saved_id and not current:
            options.insert(0, saved_voice_name)
    return options, current or saved_voice_name


def get_cached_minimax_voices(api_key: str, endpoint: str) -> list[dict[str, str]]:
    """按站点和凭证摘要读取当前会话中的 MiniMax 音色查询结果。"""
    cache = st.session_state.get("minimax_tts_voice_catalog_cache", {})
    cache_key = f"{endpoint}|{credential_signature(api_key)}"
    cached_voices = cache.get(cache_key, [])
    return cached_voices if isinstance(cached_voices, list) else []


def cache_minimax_voices(
    api_key: str,
    endpoint: str,
    voices: list[dict[str, str]],
):
    """缓存主动查询到的音色，避免普通控件 rerun 后重复请求 MiniMax。"""
    cache = st.session_state.setdefault("minimax_tts_voice_catalog_cache", {})
    cache_key = f"{endpoint}|{credential_signature(api_key)}"
    cache[cache_key] = voices


def render_minimax_voice_catalog(*, tr) -> tuple[list[str], dict[str, str], dict[str, str]]:
    """Load voices only on explicit request; never render connection widgets."""
    effective_api_key = minimax.get_minimax_tts_api_key()
    minimax_tts_base_url = minimax.get_minimax_tts_endpoint()
    if st.button(
        tr("Load MiniMax Voices"),
        key="load_minimax_voices_button",
        icon=":material/refresh:",
        use_container_width=True,
    ):
        try:
            available_voices = minimax.get_minimax_voice_catalog(
                api_key=effective_api_key,
                endpoint=minimax_tts_base_url,
                voice_type="all",
            )
        except Exception as exc:
            # 这里必须把异常暴露给用户并记录日志。账号区域不匹配、Key 权限不足
            # 或网络失败都很常见，静默返回空列表会让用户误以为账号没有音色。
            logger.warning(f"load MiniMax voices failed: {exc}")
            st.error(tr("MiniMax Voices Load Failed").format(error=str(exc)))
        else:
            cache_minimax_voices(
                effective_api_key,
                minimax_tts_base_url,
                available_voices,
            )
            st.success(tr("MiniMax Voices Loaded").format(count=len(available_voices)))

    available_voices = get_cached_minimax_voices(
        effective_api_key,
        minimax_tts_base_url,
    )
    voice_labels = {
        f"minimax:{item['voice_id']}": (
            f"{item['voice_name']} ({item['voice_id']})"
            if item["voice_name"] != item["voice_id"]
            else item["voice_id"]
        )
        for item in available_voices
    }
    configured_voice_id = str(
        config.minimax_tts.get("voice_id", minimax.MINIMAX_TTS_DEFAULT_VOICE)
        or minimax.MINIMAX_TTS_DEFAULT_VOICE
    ).strip()
    configured_voice = f"minimax:{configured_voice_id}"
    # 尚未点击获取音色、接口暂时不可用或配置使用列表外克隆音色时，仍保留
    # 当前 Voice ID，确保原有生成流程不依赖远端音色查询结果。
    voice_labels.setdefault(configured_voice, configured_voice_id)
    voice_types = {
        f"minimax:{item['voice_id']}": item.get("voice_type", "")
        for item in available_voices
    }
    return list(voice_labels), voice_labels, voice_types
