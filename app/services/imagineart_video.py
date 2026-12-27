"""通过 ImagineArt 的异步生成接口生成文本视频素材。"""

import hashlib
import math
import os
import re
import time
from dataclasses import dataclass, field
from urllib.parse import urlsplit

import requests
from loguru import logger

from app.config import config
from app.models.schema import MaterialInfo, VideoAspect
from app.services import generation_progress
from app.services.video_task_download import download_content
from app.utils.request_logging import sanitize_payload, trace_http_call

PROVIDER = "imagineart"
BASE_URL = "https://api.imagine.art/v1"
API_KEY_URL = "https://platform.imagine.art"
DOCS_URL = "https://platform.imagine.art/docs"
MODELS_URL = "https://platform.imagine.art/docs"
DEFAULT_MODEL = "seedance-2.0-mini"
MAX_PROMPT_LENGTH = 2000
_ACTIVE_STATUSES = {"pending", "processing"}


@dataclass(frozen=True)
class VideoModel:
    label: str
    seconds: int
    resolution: str
    # 各模型的输入合同不同：时长可能是整数或枚举字符串，
    # 有的模型不接受 resolution 或 generate_audio，未声明的字段一律不发送。
    duration_is_enum: bool = False
    send_silent: bool = False


# 只列出接受纯文本、并支持 16:9、9:16 和 1:1 的模型，按各模型合同取常用规格。
# 字段与取值来自公开目录 GET /v1/models，接口会拒绝目录之外的字段。
MODELS = {
    DEFAULT_MODEL: VideoModel("Seedance 2.0 Mini", 5, "480P"),
    "seedance-2.0-fast": VideoModel("Seedance 2.0 Fast", 5, "480P"),
    "kling-2.6-pro": VideoModel("Kling 2.6 Pro", 5, "", duration_is_enum=True, send_silent=True),
    "minimax-h3-turbo": VideoModel("MiniMax H3 Turbo", 5, "480P", send_silent=True),
    "happy-wan": VideoModel("Happy Wan", 5, "480P", send_silent=True),
}


class ImagineArtVideoError(RuntimeError):
    def __init__(self, message: str, task_id: str = ""):
        super().__init__(message)
        self.task_id = task_id


@dataclass(frozen=True)
class VideoSettings:
    key: str = field(repr=False)
    model: str
    poll_interval: float
    run_timeout: float

    def charge_signature(self) -> str:
        # 确认绑定 Key 与模型，避免排队后使用已被其他会话修改的付费配置。
        return hashlib.sha256(f"{self.key}\0{self.model}".encode()).hexdigest()


def get_api_key(settings=None) -> str:
    values = config.app if settings is None else settings
    return str(values.get("imagineart_api_key") or "").strip() or os.getenv("IMAGINE_API_KEY", "").strip()


def configured_model(settings) -> str:
    return str(settings.get("imagineart_video_model") or "").strip() or DEFAULT_MODEL


def _seconds(values, key, default, minimum, maximum):
    try:
        seconds = float(values.get(key, default))
    except (TypeError, ValueError, OverflowError):
        return default
    return min(max(seconds, minimum), maximum) if math.isfinite(seconds) else default


def video_settings(settings=None) -> VideoSettings:
    values = config.app if settings is None else settings
    key = get_api_key(values)
    if not key:
        raise ImagineArtVideoError("ImagineArt video generation requires an API key")
    model = configured_model(values)
    if model not in MODELS:
        raise ImagineArtVideoError("Unsupported ImagineArt text-to-video model")
    return VideoSettings(
        key, model,
        _seconds(values, "imagineart_video_poll_interval", 5, 2, 60),
        _seconds(values, "imagineart_video_run_timeout", 1800, 30, 7200),
    )


def build_payload(model: str, prompt: str, aspect: VideoAspect) -> dict:
    profile = MODELS[model]
    inputs = {
        "prompt": prompt,
        "aspect_ratio": aspect.value,
        "duration": str(profile.seconds) if profile.duration_is_enum else profile.seconds,
    }
    if profile.resolution:
        inputs["resolution"] = profile.resolution
    if profile.send_silent:
        inputs["generate_audio"] = False
    return {"model": model, "input": inputs}


def prepare_prompt(search_term) -> str:
    prompt = str(search_term or "").strip()
    if not prompt or len(prompt) > MAX_PROMPT_LENGTH:
        raise ImagineArtVideoError(
            f"ImagineArt video prompt must contain 1–{MAX_PROMPT_LENGTH} characters"
        )
    return prompt


def _request(method, url, **kwargs):
    verify = config.app.get("tls_verify", True)
    if isinstance(verify, str):
        verify = verify.strip().lower() not in {"false", "0", "off", "no", ""}
    return trace_http_call(
        method, getattr(requests, method.lower()), url,
        proxies=config.proxy, verify=bool(verify), allow_redirects=False, **kwargs,
    )


def _object(value):
    return value if isinstance(value, dict) else {}


def _json(response):
    try:
        return _object(response.json())
    except (ValueError, TypeError):
        return {}


def _details(body, key):
    error = body.get("error")
    parts = [body.get("code"), body.get("message")]
    if isinstance(error, dict):
        parts += [error.get("code"), error.get("message")]
    elif isinstance(error, str):
        parts.append(error)
    message = " ".join(str(item) for item in parts if item)
    return str(sanitize_payload(message.replace(key, "***")))[:500]


def _headers(settings):
    return {"Authorization": f"Bearer {settings.key}"}


def _submit(payload, settings):
    # ImagineArt 没有幂等键合同：提交只发一次。无响应、408 或 5xx 时生成可能已经
    # 被接受并计费，绝不自动重发，避免同一段素材产生第二笔费用。
    url = f"{BASE_URL}/video/generate"
    try:
        with _request(
            "POST", url, json=payload, headers=_headers(settings), timeout=(15, 60)
        ) as response:
            status_code, body = response.status_code, _json(response)
    except requests.RequestException:
        status_code, body = 0, {}
    detail = _details(body, settings.key)
    if status_code in {0, 408} or status_code >= 500 or 300 <= status_code < 400:
        raise ImagineArtVideoError(
            f"ImagineArt submission unconfirmed: HTTP {status_code or 'no response'} {detail}; "
            "check the ImagineArt generation history before retrying"
        )
    if status_code not in {200, 202}:
        raise ImagineArtVideoError(
            f"ImagineArt video request rejected: HTTP {status_code} {detail}"
        )
    generation_id = _object(body.get("data")).get("id")
    if not isinstance(generation_id, str) or not re.fullmatch(
        r"[A-Za-z0-9_-]{1,128}", generation_id
    ):
        raise ImagineArtVideoError(
            "ImagineArt accepted the request without a valid generation ID; "
            "check the ImagineArt generation history"
        )
    return generation_id


def _wait(generation_id, settings):
    status_url = f"{BASE_URL}/generations/{generation_id}/status"
    deadline = time.monotonic() + settings.run_timeout
    failures = 0
    previous_status = ""
    generation_progress.remote(PROVIDER, generation_id)
    while (remaining := deadline - time.monotonic()) > 0:
        timeout = min(30, remaining / 2)
        retry_after = 0.0
        try:
            with _request(
                "GET", status_url, headers=_headers(settings), timeout=(timeout, timeout)
            ) as response:
                status_code, body = response.status_code, _json(response)
                if status_code == 429:
                    try:
                        retry_after = min(float(response.headers.get("Retry-After", 0)), 60)
                    except (TypeError, ValueError):
                        retry_after = 0.0
        except requests.RequestException:
            status_code, body = 503, {}
        if status_code in {408, 429, 500, 502, 503, 504}:
            failures += 1
            generation_progress.remote(PROVIDER, generation_id, retrying=True)
            if failures > 5:
                raise ImagineArtVideoError(
                    f"ImagineArt polling failed (HTTP {status_code})", generation_id
                )
        elif status_code != 200:
            raise ImagineArtVideoError(
                f"ImagineArt generation status unavailable: HTTP {status_code} "
                f"{_details(body, settings.key)}",
                generation_id,
            )
        else:
            failures = 0
            data = _object(body.get("data"))
            status = data.get("status")
            if status == "completed":
                generation_progress.remote(PROVIDER, generation_id, status)
                return data
            if status == "failed":
                raise ImagineArtVideoError(
                    f"ImagineArt video generation failed: {_details(body, settings.key)}",
                    generation_id,
                )
            if status not in _ACTIVE_STATUSES:
                raise ImagineArtVideoError(
                    "ImagineArt returned an unknown generation status", generation_id
                )
            generation_progress.remote(PROVIDER, generation_id, status)
            if status != previous_status:
                logger.info(
                    f"ImagineArt video generation: id={generation_id}, status={status}"
                )
                previous_status = status
        wait = max(settings.poll_interval, retry_after)
        time.sleep(min(wait, max(deadline - time.monotonic(), 0)))
    raise ImagineArtVideoError(
        "ImagineArt video generation exceeded the local wait timeout", generation_id
    )


def _download_request(method, url, **kwargs):
    # 结果是短期签名链接：只允许 HTTPS，且下载请求不携带 ImagineArt Key。
    parts = urlsplit(url)
    if parts.scheme != "https" or not parts.hostname or parts.username or parts.password:
        raise ValueError("ImagineArt returned an invalid video URL")
    return _request(method, url, **kwargs)


def generate_video(*, search_term, video_aspect, output_dir, settings: VideoSettings) -> MaterialInfo:
    prompt = prepare_prompt(search_term)
    try:
        aspect = VideoAspect(video_aspect)
    except ValueError:
        raise ImagineArtVideoError(
            "ImagineArt video requires an aspect ratio of 16:9, 9:16 or 1:1"
        ) from None
    generation_progress.submitting(PROVIDER)
    generation_id = _submit(build_payload(settings.model, prompt, aspect), settings)
    data = _wait(generation_id, settings)
    videos = data.get("videos")
    url = next((
        item["url"] for item in videos
        if isinstance(item, dict) and isinstance(item.get("url"), str) and item["url"]
    ), "") if isinstance(videos, list) else ""
    if not url:
        raise ImagineArtVideoError(
            "ImagineArt completed without a downloadable video", generation_id
        )
    try:
        path, duration, width, height = download_content(
            _download_request, provider=PROVIDER, task_id=generation_id,
            url=url, headers={}, output_dir=output_dir,
        )
    except Exception as exc:
        raise ImagineArtVideoError(
            f"ImagineArt video download or validation failed ({type(exc).__name__}); "
            "keep the generation ID",
            generation_id,
        ) from None
    return MaterialInfo(
        provider=PROVIDER, url=str(path), duration=duration,
        source_info={
            "provider": PROVIDER, "search_term": prompt, "asset_id": generation_id,
            "rendition": {"id": settings.model, "width": width, "height": height},
        },
    )
