"""通过 HiAPI 的统一异步任务接口生成文本视频素材。"""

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
from app.models.llm_provider import HIAPI_WEBUI_TRACKING_QUERY
from app.models.schema import MaterialInfo, VideoAspect
from app.services import generation_progress
from app.services.video_task_download import download_content
from app.utils.request_logging import sanitize_payload, trace_http_call

PROVIDER = "hiapi"
TASKS_URL = "https://api.hiapi.sh/v1/tasks"
MODELS_URL = f"https://hiapi.ai/en/models?type=video&{HIAPI_WEBUI_TRACKING_QUERY}&utm_content=video_models"
DEFAULT_MODEL = "seedance-2.0-mini"
_TASK_PROGRESS = {
    "queued": "queued",
    "handling": "running",
    "archiving": "processing",
    "success": "success",
    "fail": "failed",
}


@dataclass(frozen=True)
class VideoModel:
    label: str
    seconds: int
    resolution: str
    min_prompt_length: int = 3
    max_prompt_length: int = 20000
    supports_square: bool = True


# 仅提供支持纯文本的模型。按各模型的接口约束选择短片规格。
MODELS = {
    DEFAULT_MODEL: VideoModel("Seedance 2.0 Mini", 4, "480p"),
    "seedance-2.0-fast": VideoModel("Seedance 2.0 Fast", 4, "480p"),
    "seedance-2.0": VideoModel("Seedance 2.0", 4, "480p"),
    "seedance-2.5/text-to-video": VideoModel("Seedance 2.5", 4, "720p"),
    "ltx-2.5-fast/text-to-video": VideoModel("LTX 2.5 Fast", 4, "720p", 1, 5000, False),
}


class HiAPIVideoError(RuntimeError):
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
        return hashlib.sha256(f"{self.key}\0{self.model}".encode()).hexdigest()


def get_api_key(settings=None) -> str:
    values = config.app if settings is None else settings
    return (
        str(values.get("hiapi_video_api_key") or "").strip()
        or os.getenv("HIAPI_VIDEO_API_KEY", "").strip()
        or str(values.get("hiapi_api_key") or "").strip()
    )


def configured_model(settings) -> str:
    return str(settings.get("hiapi_video_model") or "").strip() or DEFAULT_MODEL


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
        raise HiAPIVideoError("HiAPI video generation requires an API key")
    model = configured_model(values)
    if model not in MODELS:
        raise HiAPIVideoError("Unsupported HiAPI text-to-video model")
    return VideoSettings(
        key, model,
        _seconds(values, "hiapi_video_poll_interval", 5, 2, 60),
        _seconds(values, "hiapi_video_run_timeout", 1800, 30, 7200),
    )


def validate_aspect(model: str, video_aspect) -> VideoAspect:
    try:
        aspect = VideoAspect(video_aspect)
    except ValueError:
        raise HiAPIVideoError("HiAPI video requires an aspect ratio of 16:9, 9:16 or 1:1") from None
    if aspect == VideoAspect.square and not MODELS[model].supports_square:
        raise HiAPIVideoError(f"{MODELS[model].label} supports only 16:9 and 9:16")
    return aspect


def prepare_prompt(model: str, search_term: str) -> str:
    profile = MODELS[model]
    prompt = str(search_term or "").strip()
    if not prompt or len(prompt) > profile.max_prompt_length:
        raise HiAPIVideoError(
            f"HiAPI video prompt must contain 1–{profile.max_prompt_length} characters"
        )
    # 关键词可能只有一两个字。补全为描述画面的提示词，保留原有主题。
    if len(prompt) < profile.min_prompt_length:
        prompt = f"Show {prompt}"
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
    except ValueError:
        return {}


def _details(body, key):
    error = _object(body.get("error")) or body
    message = " ".join(str(item) for item in (error.get("code"), error.get("message")) if item)
    return str(sanitize_payload(message.replace(key, "***")))[:500]


def _wait(task_id, task_url, headers, settings):
    deadline = time.monotonic() + settings.run_timeout
    failures = 0
    previous_status = ""
    generation_progress.remote(PROVIDER, task_id)
    while (remaining := deadline - time.monotonic()) > 0:
        timeout = min(30, remaining / 2)
        try:
            with _request("GET", task_url, headers=headers, timeout=(timeout, timeout)) as response:
                status_code, body = response.status_code, _json(response)
        except requests.RequestException:
            status_code, body = 503, {}
        if status_code in {408, 429, 500, 502, 503, 504}:
            failures += 1
            generation_progress.remote(PROVIDER, task_id, retrying=True)
            if failures > 5:
                raise HiAPIVideoError(f"HiAPI polling failed (HTTP {status_code})", task_id)
        elif status_code != 200 or body.get("code") != 200:
            raise HiAPIVideoError(
                f"HiAPI task status unavailable: HTTP {status_code} {_details(body, settings.key)}",
                task_id,
            )
        else:
            failures = 0
            task = _object(body.get("data"))
            status = task.get("status")
            if not isinstance(status, str) or status not in _TASK_PROGRESS:
                raise HiAPIVideoError("HiAPI returned an unknown task status", task_id)
            generation_progress.remote(PROVIDER, task_id, _TASK_PROGRESS[status])
            if status != previous_status:
                logger.info(f"HiAPI video task: id={task_id}, status={status}")
                previous_status = status
            if status == "fail":
                raise HiAPIVideoError(f"HiAPI video task failed: {_details(task, settings.key)}", task_id)
            if status == "success":
                return task
        time.sleep(min(settings.poll_interval, max(deadline - time.monotonic(), 0)))
    raise HiAPIVideoError("HiAPI video task exceeded the local wait timeout", task_id)


def _download_request(method, url, **kwargs):
    # 成品直链和重定向均只允许 HTTPS，下载请求不携带 HiAPI Key。
    parts = urlsplit(url)
    if parts.scheme != "https" or not parts.hostname or parts.username or parts.password:
        raise ValueError("HiAPI returned an invalid video URL")
    return _request(method, url, **kwargs)


def generate_video(*, search_term, video_aspect, output_dir, settings: VideoSettings) -> MaterialInfo:
    profile = MODELS[settings.model]
    prompt = prepare_prompt(settings.model, search_term)
    aspect = validate_aspect(settings.model, video_aspect)
    headers = {"Authorization": f"Bearer {settings.key}"}
    payload = {
        "model": settings.model,
        "input": {
            "prompt": prompt, "duration": profile.seconds, "resolution": profile.resolution,
            "aspect_ratio": aspect.value, "generate_audio": False,
        },
    }
    generation_progress.submitting(PROVIDER)
    try:
        with _request("POST", TASKS_URL, json=payload, headers=headers, timeout=(15, 60)) as response:
            status_code, body = response.status_code, _json(response)
    except requests.RequestException:
        raise HiAPIVideoError(
            "HiAPI submission returned no response; check the console before retrying"
        ) from None
    detail = _details(body, settings.key)
    if status_code >= 500 or 300 <= status_code < 400 or status_code == 408:
        raise HiAPIVideoError(
            f"HiAPI submission unconfirmed: HTTP {status_code} {detail}; check the console before retrying"
        )
    if status_code != 200 or body.get("code") != 200:
        raise HiAPIVideoError(f"HiAPI video request rejected: HTTP {status_code} {detail}")
    task_id = _object(body.get("data")).get("taskId")
    if not isinstance(task_id, str) or not re.fullmatch(r"[A-Za-z0-9_-]+", task_id) or settings.key in task_id:
        raise HiAPIVideoError("HiAPI accepted the request without a valid task ID; check the console")

    task = _wait(task_id, f"{TASKS_URL}/{task_id}", headers, settings)
    outputs = task.get("output")
    url = next((
        item["url"] for item in outputs
        if isinstance(item, dict) and item.get("type") == "video"
        and isinstance(item.get("url"), str) and item["url"]
    ), "") if isinstance(outputs, list) else ""
    if not url:
        raise HiAPIVideoError("HiAPI completed without a downloadable video", task_id)
    try:
        path, duration, width, height = download_content(
            _download_request, provider=PROVIDER, task_id=task_id,
            url=url, headers={}, output_dir=output_dir,
        )
    except Exception as exc:
        raise HiAPIVideoError(
            f"HiAPI video download or validation failed ({type(exc).__name__})", task_id,
        ) from None
    return MaterialInfo(
        provider=PROVIDER, url=str(path), duration=duration,
        source_info={
            "provider": PROVIDER, "search_term": prompt, "asset_id": task_id,
            "rendition": {"id": settings.model, "width": width, "height": height},
        },
    )
