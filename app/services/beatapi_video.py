"""通过 BeatAPI 的异步视频任务接口生成文本视频素材。"""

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

PROVIDER = "beatapi"
BASE_URL = "https://api.beatapi.io/v1"
API_KEY_URL = "https://beatapi.io/dashboard/apikeys"
DOCS_URL = "https://beatapi.io/docs/video-api"
MODELS_URL = "https://beatapi.io/pricing"
DEFAULT_MODEL = "muse-video-2"
_ACTIVE_STATUSES = {"queued", "processing"}


@dataclass(frozen=True)
class VideoModel:
    label: str
    seconds: int
    resolution: str
    # 各模型的输入合同不同：部分模型不接受 generate_audio 或 resolution，
    # 未声明的字段一律不发送；max_prompt_length 对齐公开目录合同上限。
    send_silent: bool = False
    max_prompt_length: int = 5000


# 只列出接受纯文本、并支持 16:9、9:16 和 1:1 的现网可用模型，按各模型合同取 5 秒常用规格。
# 字段与取值来自公开目录 GET /v1/media/models 与 https://beatapi.io/pricing（2026-12-23）：
# - muse-video-2: 720p, $0.01/s ($0.05 / 5s clip), 支持 generate_audio=false
# - happywan: 480p, $0.0353/s (~$0.18 / 5s clip), 支持 generate_audio=false, prompt <= 20000
# - kling-v4-flash: 720p, $0.0799/s (~$0.40 / 5s clip), 不声明 generate_audio
# - seedance-2.6-flash: 720p, ~$0.0816/s (~$0.41 / 5s clip), 支持 generate_audio=false
MODELS = {
    DEFAULT_MODEL: VideoModel("Muse Video 2", 5, "720p", send_silent=True),
    "happywan": VideoModel("HappyWan", 5, "480p", send_silent=True, max_prompt_length=20000),
    "kling-v4-flash": VideoModel("Kling V4 Flash", 5, "720p"),
    "seedance-2.6-flash": VideoModel("Seedance 2.6 Flash", 5, "720p", send_silent=True),
}


class BeatAPIVideoError(RuntimeError):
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
        str(values.get("beatapi_video_api_key") or "").strip()
        or os.getenv("BEATAPI_VIDEO_API_KEY", "").strip()
        or os.getenv("BEATAPI_API_KEY", "").strip()
        or str(values.get("beatapi_api_key") or "").strip()
    )


def configured_model(settings) -> str:
    return str(settings.get("beatapi_video_model") or "").strip() or DEFAULT_MODEL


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
        raise BeatAPIVideoError("BeatAPI video generation requires an API key")
    model = configured_model(values)
    if model not in MODELS:
        raise BeatAPIVideoError("Unsupported BeatAPI text-to-video model")
    return VideoSettings(
        key, model,
        _seconds(values, "beatapi_video_poll_interval", 8, 2, 60),
        _seconds(values, "beatapi_video_run_timeout", 1800, 30, 7200),
    )


def build_payload(model: str, prompt: str, aspect: VideoAspect) -> dict:
    profile = MODELS[model]
    payload = {
        "model": model,
        "prompt": prompt,
        "aspect_ratio": aspect.value,
        "duration": profile.seconds,
    }
    if profile.resolution:
        payload["resolution"] = profile.resolution
    if profile.send_silent:
        payload["generate_audio"] = False
    return payload


def prepare_prompt(model: str, search_term) -> str:
    profile = MODELS.get(model)
    if profile is None:
        raise BeatAPIVideoError("Unsupported BeatAPI text-to-video model")
    prompt = str(search_term or "").strip()
    if not prompt or len(prompt) > profile.max_prompt_length:
        raise BeatAPIVideoError(
            f"BeatAPI video prompt must contain 1–{profile.max_prompt_length} characters"
        )
    return prompt


def _no_netrc_auth(request):
    return request


def _request(method, url, **kwargs):
    verify = config.app.get("tls_verify", True)
    if isinstance(verify, str):
        verify = verify.strip().lower() not in {"false", "0", "off", "no", ""}
    return trace_http_call(
        method, getattr(requests, method.lower()), url,
        proxies=config.proxy, verify=bool(verify), allow_redirects=False,
        auth=_no_netrc_auth, **kwargs,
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
    parts = []
    if isinstance(error, dict):
        parts += [error.get("code"), error.get("message")]
    elif isinstance(error, str):
        parts.append(error)
    for field_name in ("code", "message", "error_code", "error_message"):
        value = body.get(field_name)
        if value and value not in parts:
            parts.append(value)
    message = " ".join(str(item) for item in parts if item)
    if key:
        message = message.replace(key, "***")
    return str(sanitize_payload(message))[:500]


def _headers(settings):
    return {"Authorization": f"Bearer {settings.key}"}


def _positive_seconds(value) -> float:
    try:
        seconds = float(value)
    except (TypeError, ValueError, OverflowError):
        return 0.0
    return seconds if math.isfinite(seconds) and seconds > 0 else 0.0


def _submit(payload, settings):
    # 提交严格只发一次：无响应、408、3xx 或 5xx 时任务可能已被受理并扣费，
    # 绝不自动重发，避免同一段素材产生第二笔费用。
    url = f"{BASE_URL}/videos/tasks"
    try:
        with _request(
            "POST", url, json=payload, headers=_headers(settings), timeout=(15, 60)
        ) as response:
            status_code, body = response.status_code, _json(response)
    except requests.RequestException:
        status_code, body = 0, {}
    detail = _details(body, settings.key)
    if status_code in {0, 408} or status_code >= 500 or 300 <= status_code < 400:
        raise BeatAPIVideoError(
            f"BeatAPI submission unconfirmed: HTTP {status_code or 'no response'} {detail}; "
            "check the BeatAPI task history before retrying"
        )
    if status_code not in {200, 201, 202}:
        raise BeatAPIVideoError(
            f"BeatAPI video request rejected: HTTP {status_code} {detail}"
        )
    data = _object(body.get("data"))
    task_id = data.get("id")
    if (
        not isinstance(task_id, str)
        or not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", task_id)
        or settings.key in task_id
    ):
        raise BeatAPIVideoError(
            "BeatAPI accepted the request without a valid task ID; "
            "check the BeatAPI task history"
        )
    return task_id, _positive_seconds(data.get("poll_after_seconds"))


def _wait(task_id, settings, initial_poll_after: float = 0.0):
    status_url = f"{BASE_URL}/tasks/{task_id}"
    deadline = time.monotonic() + settings.run_timeout
    failures = 0
    previous_status = ""
    generation_progress.remote(PROVIDER, task_id)
    if initial_poll_after > 0:
        remaining = deadline - time.monotonic()
        if remaining > 0:
            time.sleep(min(initial_poll_after, remaining))
    while (remaining := deadline - time.monotonic()) > 0:
        timeout = min(30, remaining / 2)
        retry_after = 0.0
        poll_after = 0.0
        try:
            with _request(
                "GET", status_url, headers=_headers(settings), timeout=(timeout, timeout)
            ) as response:
                status_code, body = response.status_code, _json(response)
                if status_code == 429:
                    retry_after = max(
                        _positive_seconds(response.headers.get("Retry-After")),
                        _positive_seconds(_object(body.get("error")).get("retry_after_seconds")),
                    )
        except requests.RequestException:
            status_code, body = 503, {}
        if status_code in {408, 429, 500, 502, 503, 504}:
            failures += 1
            generation_progress.remote(PROVIDER, task_id, retrying=True)
            if failures > 5:
                raise BeatAPIVideoError(
                    f"BeatAPI polling failed (HTTP {status_code})", task_id
                )
        elif status_code != 200:
            raise BeatAPIVideoError(
                f"BeatAPI task status unavailable: HTTP {status_code} "
                f"{_details(body, settings.key)}",
                task_id,
            )
        else:
            failures = 0
            data = _object(body.get("data"))
            status = data.get("status")
            if not isinstance(status, str):
                raise BeatAPIVideoError(
                    "BeatAPI returned an invalid task status", task_id
                )
            if status == "succeeded":
                generation_progress.remote(PROVIDER, task_id, status)
                return data
            if status == "failed":
                raise BeatAPIVideoError(
                    f"BeatAPI video generation failed: {_details(data, settings.key)}",
                    task_id,
                )
            if status not in _ACTIVE_STATUSES:
                raise BeatAPIVideoError(
                    "BeatAPI returned an unknown task status", task_id
                )
            poll_after = _positive_seconds(data.get("poll_after_seconds"))
            generation_progress.remote(PROVIDER, task_id, status)
            if status != previous_status:
                logger.info(
                    f"BeatAPI video task: id={task_id}, status={status}"
                )
                previous_status = status
        wait = max(settings.poll_interval, poll_after, retry_after)
        time.sleep(min(wait, max(deadline - time.monotonic(), 0)))
    raise BeatAPIVideoError(
        "BeatAPI video generation exceeded the local wait timeout", task_id
    )


def _extract_video_url(data) -> str:
    output = _object(data.get("output"))
    media = output.get("media")
    if isinstance(media, list):
        video_url = next((
            item["url"] for item in media
            if isinstance(item, dict) and item.get("type") == "video"
            and isinstance(item.get("url"), str) and item["url"]
        ), "")
        if video_url:
            return video_url
    primary_url = output.get("url")
    return primary_url if isinstance(primary_url, str) and primary_url else ""


def _download_request(method, url, **kwargs):
    # 结果是托管下载链接：只允许 HTTPS，且下载请求不携带 BeatAPI Key。
    parts = urlsplit(url)
    if parts.scheme != "https" or not parts.hostname or parts.username or parts.password:
        raise ValueError("BeatAPI returned an invalid video URL")
    return _request(method, url, **kwargs)


def generate_video(*, search_term, video_aspect, output_dir, settings: VideoSettings) -> MaterialInfo:
    prompt = prepare_prompt(settings.model, search_term)
    try:
        aspect = VideoAspect(video_aspect)
    except ValueError:
        raise BeatAPIVideoError(
            "BeatAPI video requires an aspect ratio of 16:9, 9:16 or 1:1"
        ) from None
    generation_progress.submitting(PROVIDER)
    task_id, initial_poll_after = _submit(build_payload(settings.model, prompt, aspect), settings)
    data = _wait(task_id, settings, initial_poll_after=initial_poll_after)
    url = _extract_video_url(data)
    if not url:
        raise BeatAPIVideoError(
            "BeatAPI completed without a downloadable video", task_id
        )
    try:
        path, duration, width, height = download_content(
            _download_request, provider=PROVIDER, task_id=task_id,
            url=url, headers={}, output_dir=output_dir,
        )
    except Exception as exc:
        raise BeatAPIVideoError(
            f"BeatAPI video download or validation failed ({type(exc).__name__}); "
            "keep the task ID",
            task_id,
        ) from None
    return MaterialInfo(
        provider=PROVIDER, url=str(path), duration=duration,
        source_info={
            "provider": PROVIDER, "search_term": prompt, "asset_id": task_id,
            "rendition": {"id": settings.model, "width": width, "height": height},
        },
    )
