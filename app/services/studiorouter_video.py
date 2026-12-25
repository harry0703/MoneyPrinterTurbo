"""通过 Studio Router 的异步视频接口生成文本视频素材。"""

import hashlib
import math
import os
import re
import time
import uuid
from dataclasses import dataclass, field
from urllib.parse import urlsplit

import requests
from loguru import logger

from app import __version__
from app.config import config
from app.models.schema import MaterialInfo, VideoAspect
from app.services import generation_progress
from app.services.video_task_download import download_content
from app.utils.request_logging import sanitize_payload, trace_http_call

PROVIDER = "studiorouter"
BASE_URL = "https://api.studiorouter.com/v1"
API_KEY_URL = "https://studiorouter.com/dashboard#keys"
DOCS_URL = "https://studiorouter.com/docs"
MODELS_URL = "https://studiorouter.com/models"
DEFAULT_MODEL = "muse-video-2"
MAX_PROMPT_LENGTH = 2000
SUBMIT_ATTEMPTS = 3
_ACTIVE_STATUSES = {"queued", "running"}
_FAILED_STATUSES = {"failed", "blocked", "canceled"}
# Names the calling application only; carries no user data.
USER_AGENT = f"MoneyPrinterTurbo/{__version__}"


@dataclass(frozen=True)
class VideoModel:
    label: str
    seconds: int
    resolution: str
    # 部分模型没有音频开关，此时不发送 audio。
    audio_switch: bool = True


# 只列出接受纯文本、并支持 16:9、9:16 和 1:1 的模型。字段与取值来自公开目录 GET /v1/models。
MODELS = {
    DEFAULT_MODEL: VideoModel("Muse Video 2", 5, "720p", audio_switch=False),
    "happywan": VideoModel("HappyWan (Wan 4.0)", 5, "720p"),
    "wan-3.0": VideoModel("Wan 3.0", 5, "720p"),
    "seedance-2.6-flash": VideoModel("Seedance 2.6 Flash", 5, "720p"),
    "kling-v4.0": VideoModel("Kling 4.0", 5, "720p", audio_switch=False),
    "h3-max": VideoModel("MiniMax H3 Max", 5, "768p", audio_switch=False),
    "pixverse-v7": VideoModel("PixVerse v7", 5, "720p"),
}


class StudioRouterVideoError(RuntimeError):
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
    return (
        str(values.get("studiorouter_api_key") or "").strip()
        or os.getenv("STUDIOROUTER_API_KEY", "").strip()
    )


def configured_model(settings) -> str:
    return str(settings.get("studiorouter_video_model") or "").strip() or DEFAULT_MODEL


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
        raise StudioRouterVideoError("Studio Router video generation requires an API key")
    model = configured_model(values)
    if model not in MODELS:
        raise StudioRouterVideoError("Unsupported Studio Router text-to-video model")
    return VideoSettings(
        key, model,
        _seconds(values, "studiorouter_video_poll_interval", 5, 2, 60),
        _seconds(values, "studiorouter_video_run_timeout", 1800, 30, 7200),
    )


def build_payload(model: str, prompt: str, aspect: VideoAspect) -> dict:
    profile = MODELS[model]
    payload = {
        "model": model, "prompt": prompt, "duration": profile.seconds,
        "resolution": profile.resolution, "aspect_ratio": aspect.value,
        # 首选供应商失败时由服务端在同一 Job 内换下一家，失败的尝试不计费。
        "fallback": True,
    }
    if profile.audio_switch:
        payload["audio"] = False
    return payload


def prepare_prompt(search_term) -> str:
    prompt = str(search_term or "").strip()
    if not prompt or len(prompt) > MAX_PROMPT_LENGTH:
        raise StudioRouterVideoError(
            f"Studio Router video prompt must contain 1–{MAX_PROMPT_LENGTH} characters"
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
    error = _object(body.get("error"))
    message = " ".join(str(item) for item in (error.get("code"), error.get("message")) if item)
    return str(sanitize_payload(message.replace(key, "***")))[:500]


def _headers(settings):
    return {"Authorization": f"Bearer {settings.key}", "User-Agent": USER_AGENT}


def _submit(payload, settings):
    # Studio Router 以 Idempotency-Key 去重：重复提交同一个 Key 只会返回原 Job，不会再次计费。
    headers = {**_headers(settings), "Idempotency-Key": f"mpt-{uuid.uuid4().hex}"}
    for attempt in range(1, SUBMIT_ATTEMPTS + 1):
        try:
            with _request(
                "POST", f"{BASE_URL}/videos", json=payload, headers=headers, timeout=(15, 60)
            ) as response:
                status_code, body = response.status_code, _json(response)
        except requests.RequestException:
            status_code, body = 0, {}
        unconfirmed = status_code in {0, 408} or status_code >= 500
        if unconfirmed and attempt < SUBMIT_ATTEMPTS:
            generation_progress.remote(PROVIDER, "", retrying=True)
            time.sleep(attempt)
            continue
        if status_code not in {200, 202}:
            detail = _details(body, settings.key)
            # 只有提交结果不确定时才会重试。后一次被拒绝不能排除前一次已创建 Job。
            if unconfirmed or attempt > 1 or 300 <= status_code < 400:
                raise StudioRouterVideoError(
                    f"Studio Router submission unconfirmed: HTTP {status_code or 'no response'} "
                    f"{detail}; check the Studio Router dashboard before retrying"
                )
            raise StudioRouterVideoError(
                f"Studio Router video request rejected: HTTP {status_code} {detail}"
            )
        job_id = body.get("id")
        if not isinstance(job_id, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", job_id):
            raise StudioRouterVideoError(
                "Studio Router accepted the request without a valid job ID; "
                "check the Studio Router dashboard before retrying"
            )
        return job_id


def _wait(job_id, settings):
    job_url = f"{BASE_URL}/videos/{job_id}"
    deadline = time.monotonic() + settings.run_timeout
    failures = 0
    previous_status = ""
    generation_progress.remote(PROVIDER, job_id)
    while (remaining := deadline - time.monotonic()) > 0:
        timeout = min(30, remaining / 2)
        try:
            with _request(
                "GET", job_url, headers=_headers(settings), timeout=(timeout, timeout)
            ) as response:
                status_code, body = response.status_code, _json(response)
        except requests.RequestException:
            status_code, body = 503, {}
        if status_code in {408, 429} or status_code >= 500:
            failures += 1
            generation_progress.remote(PROVIDER, job_id, retrying=True)
            if failures > 5:
                raise StudioRouterVideoError(
                    f"Studio Router polling failed (HTTP {status_code})", job_id
                )
        elif status_code != 200:
            raise StudioRouterVideoError(
                f"Studio Router job status unavailable: HTTP {status_code} "
                f"{_details(body, settings.key)}", job_id,
            )
        else:
            failures = 0
            status = body.get("status")
            if status == "succeeded":
                generation_progress.remote(PROVIDER, job_id, status)
                return body
            if status in _FAILED_STATUSES:
                raise StudioRouterVideoError(
                    f"Studio Router video job {status}: {_details(body, settings.key)}", job_id
                )
            if status not in _ACTIVE_STATUSES:
                raise StudioRouterVideoError("Studio Router returned an unknown job status", job_id)
            generation_progress.remote(PROVIDER, job_id, status)
            if status != previous_status:
                logger.info(f"Studio Router video job: id={job_id}, status={status}")
                previous_status = status
        time.sleep(min(settings.poll_interval, max(deadline - time.monotonic(), 0)))
    raise StudioRouterVideoError("Studio Router video job exceeded the local wait timeout", job_id)


def _download_request(method, url, **kwargs):
    # 结果是公开文件链接：只允许 HTTPS，且下载请求不携带 Studio Router Key。
    parts = urlsplit(url)
    if parts.scheme != "https" or not parts.hostname or parts.username or parts.password:
        raise ValueError("Studio Router returned an invalid video URL")
    return _request(method, url, **kwargs)


def generate_video(*, search_term, video_aspect, output_dir, settings: VideoSettings) -> MaterialInfo:
    prompt = prepare_prompt(search_term)
    try:
        aspect = VideoAspect(video_aspect)
    except ValueError:
        raise StudioRouterVideoError(
            "Studio Router video requires an aspect ratio of 16:9, 9:16 or 1:1"
        ) from None
    generation_progress.submitting(PROVIDER)
    job_id = _submit(build_payload(settings.model, prompt, aspect), settings)
    output = _wait(job_id, settings).get("output")
    url = next((
        item["url"] for item in output
        if isinstance(item, dict) and isinstance(item.get("url"), str) and item["url"]
        and str(item.get("content_type") or "video/").startswith("video/")
    ), "") if isinstance(output, list) else ""
    if not url:
        raise StudioRouterVideoError("Studio Router completed without a downloadable video", job_id)
    try:
        path, duration, width, height = download_content(
            _download_request, provider=PROVIDER, task_id=job_id,
            url=url, headers={}, output_dir=output_dir,
        )
    except Exception as exc:
        raise StudioRouterVideoError(
            f"Studio Router video download or validation failed ({type(exc).__name__}); "
            "keep the job ID", job_id,
        ) from None
    return MaterialInfo(
        provider=PROVIDER, url=str(path), duration=duration,
        source_info={
            "provider": PROVIDER, "search_term": prompt, "asset_id": job_id,
            "rendition": {"id": settings.model, "width": width, "height": height},
        },
    )
