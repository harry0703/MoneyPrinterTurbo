"""HotAPI 文生视频：按模型提交异步任务，下载并验证生成的视频。"""

import hashlib
import math
import os
import re
import time
from dataclasses import dataclass, field
from urllib.parse import urlsplit

import requests

from app.config import config
from app.models.schema import MaterialInfo, VideoAspect
from app.providers.material.common import _get_tls_verify
from app.services import generation_progress
from app.services.video_task_download import VideoAspectMismatch, download_content
from app.utils.request_logging import trace_http_call

PROVIDER = "hotapi"
BASE_URL = "https://api.hotapi.ai/v1"
MODELS_URL = "https://hotapi.ai/en/pricing"
DEFAULT_MODEL = "minimax-h3-spicy"


@dataclass(frozen=True)
class VideoModel:
    label: str
    seconds: int = 4
    resolution: str = "480p"
    max_prompt_length: int | None = None
    supports_audio_toggle: bool = True


# MiniMax H3 至少 5 秒，始终生成音轨。Seedance 2.6 标准版最低为 720p。
MODELS = {
    DEFAULT_MODEL: VideoModel("MiniMax H3", seconds=5, supports_audio_toggle=False),
    "seedance-2.0-mini-spicy/text-to-video": VideoModel("Seedance 2.0 Mini"),
    "seedance-2.6-flash-spicy/text-to-video": VideoModel("Seedance 2.6 Flash"),
    "seedance-2.6-spicy/text-to-video": VideoModel("Seedance 2.6", resolution="720p"),
    "w3.0-spicy/text-to-video": VideoModel("Wan 3.0", max_prompt_length=20000),
    "happywan-spicy/text-to-video": VideoModel("HappyWan", max_prompt_length=25000),
    "berry-1.0-spicy/text-to-video": VideoModel("Berry 1.0", max_prompt_length=20000),
}


class HotAPIVideoError(RuntimeError):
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
        str(values.get("hotapi_video_api_key") or "").strip()
        or os.getenv("HOTAPI_VIDEO_API_KEY", "").strip()
        or str(values.get("hotapi_api_key") or "").strip()
    )


def configured_model(settings) -> str:
    return str(settings.get("hotapi_video_model") or "").strip() or DEFAULT_MODEL


def _seconds(value, default, minimum, maximum):
    try:
        seconds = float(value)
    except (TypeError, ValueError, OverflowError):
        return default
    return min(max(seconds, minimum), maximum) if math.isfinite(seconds) else default


def video_settings(settings=None) -> VideoSettings:
    values = config.app if settings is None else settings
    key = get_api_key(values)
    if not key:
        raise HotAPIVideoError("HotAPI video generation requires an API key")
    model = configured_model(values)
    if model not in MODELS:
        raise HotAPIVideoError("Unsupported HotAPI text-to-video model")
    return VideoSettings(
        key, model,
        _seconds(values.get("hotapi_video_poll_interval"), 5, 2, 60),
        _seconds(values.get("hotapi_video_run_timeout"), 1800, 30, 7200),
    )


def validate_aspect(video_aspect) -> VideoAspect:
    try:
        return VideoAspect(video_aspect)
    except ValueError:
        raise HotAPIVideoError("HotAPI video requires an aspect ratio of 16:9, 9:16 or 1:1") from None


def prepare_prompt(model, term):
    prompt = str(term or "").strip()
    limit = MODELS[model].max_prompt_length
    if not prompt or (limit and len(prompt) > limit):
        raise HotAPIVideoError("Invalid HotAPI video prompt length")
    return prompt


def _request(method, url, **kwargs):
    return trace_http_call(
        method, requests.post if method == "POST" else requests.get, url,
        proxies=config.proxy, verify=_get_tls_verify(), allow_redirects=False, **kwargs,
    )


def _json_request(method, url, **kwargs):
    with _request(method, url, **kwargs) as response:
        try:
            body = response.json()
        except ValueError:
            body = None
        return response.status_code, body if isinstance(body, dict) else {}


def _error_detail(body, key):
    # 只保留可用于排障的标识符，避免透传网关返回的提示词、签名链接和密钥。
    error = body.get("error")
    if not isinstance(error, dict):
        error = {}
    fields = []
    for name in ("code", "request_id"):
        value = error.get(name)
        if isinstance(value, str) and re.fullmatch(r"[\w-]{1,128}", value) and key not in value:
            fields.append(f" {name}={value}")
    return "".join(fields)


def _wait(task_id, task, headers, settings):
    deadline = time.monotonic() + settings.run_timeout
    # 超时设得很短时也要给首次查询预留时间，避免付费提交后只等待、不查单。
    poll_interval = min(settings.poll_interval, settings.run_timeout / 2)
    failures = 0
    while True:
        status = task.get("status")
        if not failures:
            generation_progress.remote(PROVIDER, task_id, status)
        if status == "succeeded":
            return task.get("output")
        if status in ("failed", "cancelled", "expired"):
            raise HotAPIVideoError(f"HotAPI task {status}{_error_detail(task, settings.key)}", task_id)
        if status not in ("pending", "queued", "processing"):
            raise HotAPIVideoError("Unknown HotAPI task status", task_id)
        time.sleep(min(poll_interval, max(0, deadline - time.monotonic())))
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise HotAPIVideoError("HotAPI task exceeded the local wait timeout", task_id)
        timeout = min(30, remaining / 2)
        try:
            code, result = _json_request(
                "GET", f"{BASE_URL}/tasks/{task_id}", headers=headers, timeout=(timeout, timeout),
            )
        except requests.RequestException:
            code, result = 503, {}
        if code in (408, 429, 500, 502, 503, 504) and failures < 5:
            failures += 1
            generation_progress.remote(PROVIDER, task_id, retrying=True)
            continue
        if code != 200 or result.get("id") != task_id:
            raise HotAPIVideoError(
                f"HotAPI polling failed (HTTP {code}){_error_detail(result, settings.key)}", task_id,
            )
        failures = 0
        task = result


def _video_url(output):
    assets = output.get("assets") if isinstance(output, dict) else None
    for asset in assets if isinstance(assets, list) else ():
        if not isinstance(asset, dict) or asset.get("type") not in (None, "video"):
            continue
        url = asset.get("url")
        if isinstance(url, str) and asset.get("role") != "last_frame":
            parts = urlsplit(url)
            if parts.scheme == "https" and parts.hostname and parts.username is None:
                return url
    raise ValueError("Missing HotAPI video URL")


def generate_video(*, search_term, video_aspect, output_dir, settings: VideoSettings, request_id: str) -> MaterialInfo:
    profile = MODELS[settings.model]
    prompt = prepare_prompt(settings.model, search_term)
    payload = {
        "prompt": prompt, "duration_seconds": profile.seconds,
        "resolution": profile.resolution, "ratio": validate_aspect(video_aspect).value,
    }
    if profile.supports_audio_toggle:
        payload["generate_audio"] = False
    headers = {"Authorization": f"Bearer {settings.key}"}
    generation_progress.submitting(PROVIDER)
    try:
        code, task = _json_request(
            "POST", f"{BASE_URL}/{settings.model}", json=payload, timeout=(15, 60),
            headers={**headers, "Idempotency-Key": hashlib.sha256(request_id.encode()).hexdigest()},
        )
    except requests.RequestException:
        raise HotAPIVideoError("HotAPI submission unconfirmed, check the console before retrying") from None
    task_id = task.get("id")
    if not isinstance(task_id, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,200}", task_id) or settings.key in task_id:
        task_id = ""
    if code not in (200, 202) or not task_id:
        raise HotAPIVideoError(
            f"HotAPI submission unconfirmed (HTTP {code}){_error_detail(task, settings.key)}, "
            "check the console before retrying", task_id,
        )
    output = _wait(task_id, task, headers, settings)
    try:
        path, duration, width, height = download_content(
            _request, provider=PROVIDER, task_id=task_id, url=_video_url(output),
            headers={}, output_dir=output_dir, expected_aspect=video_aspect,
        )
    except VideoAspectMismatch:
        raise HotAPIVideoError("HotAPI video aspect does not match the request", task_id) from None
    except Exception as exc:
        raise HotAPIVideoError(
            f"HotAPI video download or validation failed ({type(exc).__name__})", task_id,
        ) from None
    return MaterialInfo(
        provider=PROVIDER, url=str(path), duration=duration,
        source_info={
            "provider": PROVIDER, "search_term": prompt, "asset_id": task_id,
            "rendition": {"id": settings.model, "width": width, "height": height},
        },
    )
