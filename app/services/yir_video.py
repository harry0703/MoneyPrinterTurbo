"""通过 Yir 的标准异步 Job 接口生成文本视频素材。"""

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

PROVIDER = "yir"
BASE_URL = "https://gateway.yir.ai/v1"
API_KEY_URL = "https://yir.ai/console/api-keys"
DOCS_URL = "https://yir.ai/docs/guides/video-generation"
MODELS_URL = "https://yir.ai/models"
DEFAULT_MODEL = "bytedance/seedance-2.0-mini"
MAX_PROMPT_LENGTH = 2000
SUBMIT_ATTEMPTS = 3
_ACTIVE_STATUSES = {"queued", "running", "delivering"}
# Lets Yir tell which integration a request comes from; carries no user data.
USER_AGENT = f"MoneyPrinterTurbo/{__version__}"


@dataclass(frozen=True)
class VideoModel:
    label: str
    seconds: int
    resolution: str
    # 部分模型只输出带声视频，此时不发送 generate_audio。
    silent: bool = True


# 只列出接受纯文本、并支持 16:9、9:16 和 1:1 的模型，按各模型合同取最短常用规格。
MODELS = {
    DEFAULT_MODEL: VideoModel("Seedance 2.0 Mini", 5, "480p"),
    "bytedance/seedance-2.0-fast": VideoModel("Seedance 2.0 Fast", 5, "480p"),
    "alibaba/wan-3.0": VideoModel("Wan 3.0", 5, "480p"),
    "klingai/kling-2.6": VideoModel("Kling 2.6", 5, "720p"),
    "minimax/minimax-h3": VideoModel("MiniMax H3", 6, "768P", silent=False),
    "spacexai/grok-imagine-video": VideoModel("Grok Imagine Video", 6, "480p", silent=False),
}


class YirVideoError(RuntimeError):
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
    return str(values.get("yir_api_key") or "").strip() or os.getenv("YIR_API_KEY", "").strip()


def configured_model(settings) -> str:
    return str(settings.get("yir_video_model") or "").strip() or DEFAULT_MODEL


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
        raise YirVideoError("Yir video generation requires an API key")
    model = configured_model(values)
    if model not in MODELS:
        raise YirVideoError("Unsupported Yir text-to-video model")
    return VideoSettings(
        key, model,
        _seconds(values, "yir_video_poll_interval", 5, 2, 60),
        _seconds(values, "yir_video_run_timeout", 1800, 30, 7200),
    )


def build_payload(model: str, prompt: str, aspect: VideoAspect) -> dict:
    profile = MODELS[model]
    parameters = {
        "duration": profile.seconds, "resolution": profile.resolution, "aspect_ratio": aspect.value,
    }
    if profile.silent:
        parameters["generate_audio"] = False
    return {"model": model, "input": {"type": "text", "prompt": prompt}, "parameters": parameters}


def prepare_prompt(search_term) -> str:
    prompt = str(search_term or "").strip()
    if not prompt or len(prompt) > MAX_PROMPT_LENGTH:
        raise YirVideoError(f"Yir video prompt must contain 1–{MAX_PROMPT_LENGTH} characters")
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


def _submit(payload, settings):
    # Yir 以 Idempotency-Key 去重：同一 Key 和同一请求体只会返回原 Job。
    headers = {
        "Authorization": f"Bearer {settings.key}",
        "Idempotency-Key": f"mpt-{uuid.uuid4().hex}",
        "User-Agent": USER_AGENT,
    }
    url = f"{BASE_URL}/videos/generations"
    for attempt in range(1, SUBMIT_ATTEMPTS + 1):
        try:
            with _request("POST", url, json=payload, headers=headers, timeout=(15, 60)) as response:
                status_code, body = response.status_code, _json(response)
        except requests.RequestException:
            status_code, body = 0, {}
        # 提交时的 YIR_JOB_NOT_FOUND 可能是 Job 已创建，但未能读回。
        unconfirmed = (
            status_code in {0, 408}
            or status_code >= 500
            or (status_code == 404 and _object(body.get("error")).get("code") == "YIR_JOB_NOT_FOUND")
        )
        if unconfirmed and attempt < SUBMIT_ATTEMPTS:
            generation_progress.remote(PROVIDER, "", retrying=True)
            time.sleep(attempt)
            continue
        if status_code not in {200, 202}:
            detail = _details(body, settings.key)
            # 只有提交结果不确定时才会重试。后一次被拒绝不能排除前一次已创建 Job。
            if unconfirmed or attempt > 1 or 300 <= status_code < 400:
                raise YirVideoError(
                    f"Yir submission unconfirmed: HTTP {status_code or 'no response'} {detail}; "
                    "check the Yir console before retrying"
                )
            raise YirVideoError(f"Yir video request rejected: HTTP {status_code} {detail}")
        job_id = body.get("id")
        if not isinstance(job_id, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", job_id):
            raise YirVideoError(
                "Yir accepted the request without a valid job ID; check the Yir console before retrying"
            )
        return job_id, headers


def _wait(job_id, headers, settings):
    job_url = f"{BASE_URL}/jobs/{job_id}"
    deadline = time.monotonic() + settings.run_timeout
    failures = 0
    previous_status = ""
    generation_progress.remote(PROVIDER, job_id)
    while (remaining := deadline - time.monotonic()) > 0:
        timeout = min(30, remaining / 2)
        try:
            with _request("GET", job_url, headers=headers, timeout=(timeout, timeout)) as response:
                status_code, body = response.status_code, _json(response)
        except requests.RequestException:
            status_code, body = 503, {}
        if status_code in {408, 429, 500, 502, 503, 504}:
            failures += 1
            generation_progress.remote(PROVIDER, job_id, retrying=True)
            if failures > 5:
                raise YirVideoError(f"Yir polling failed (HTTP {status_code})", job_id)
        elif status_code != 200:
            raise YirVideoError(
                f"Yir job status unavailable: HTTP {status_code} {_details(body, settings.key)}", job_id,
            )
        else:
            failures = 0
            status = body.get("status")
            if status == "succeeded":
                generation_progress.remote(PROVIDER, job_id, status)
                return body
            if status in {"failed", "cancelled"}:
                raise YirVideoError(f"Yir video job {status}: {_details(body, settings.key)}", job_id)
            if status not in _ACTIVE_STATUSES:
                raise YirVideoError("Yir returned an unknown job status", job_id)
            # delivering 表示结果正在写入存储，进度条按生成中显示。
            generation_progress.remote(PROVIDER, job_id, "running" if status == "delivering" else status)
            if status != previous_status:
                logger.info(f"Yir video job: id={job_id}, status={status}")
                previous_status = status
        time.sleep(min(settings.poll_interval, max(deadline - time.monotonic(), 0)))
    raise YirVideoError("Yir video job exceeded the local wait timeout", job_id)


def _download_request(method, url, **kwargs):
    # 结果是短期签名链接：只允许 HTTPS，且下载请求不携带 Yir Key。
    parts = urlsplit(url)
    if parts.scheme != "https" or not parts.hostname or parts.username or parts.password:
        raise ValueError("Yir returned an invalid video URL")
    return _request(method, url, **kwargs)


def generate_video(*, search_term, video_aspect, output_dir, settings: VideoSettings) -> MaterialInfo:
    prompt = prepare_prompt(search_term)
    try:
        aspect = VideoAspect(video_aspect)
    except ValueError:
        raise YirVideoError("Yir video requires an aspect ratio of 16:9, 9:16 or 1:1") from None
    generation_progress.submitting(PROVIDER)
    job_id, headers = _submit(build_payload(settings.model, prompt, aspect), settings)
    job = _wait(job_id, {"Authorization": headers["Authorization"], "User-Agent": USER_AGENT}, settings)
    files = _object(job.get("result")).get("files")
    url = next((
        item["url"] for item in files
        if isinstance(item, dict) and isinstance(item.get("url"), str) and item["url"]
        and str(item.get("media_type") or "video/").startswith("video/")
    ), "") if isinstance(files, list) else ""
    if not url:
        raise YirVideoError("Yir completed without a downloadable video", job_id)
    try:
        path, duration, width, height = download_content(
            _download_request, provider=PROVIDER, task_id=job_id,
            url=url, headers={}, output_dir=output_dir,
        )
    except Exception as exc:
        raise YirVideoError(
            f"Yir video download or validation failed ({type(exc).__name__}); keep the job ID", job_id,
        ) from None
    return MaterialInfo(
        provider=PROVIDER, url=str(path), duration=duration,
        source_info={
            "provider": PROVIDER, "search_term": prompt, "asset_id": job_id,
            "rendition": {"id": settings.model, "width": width, "height": height},
        },
    )
