"""通过 Modelflare 异步生成文本视频素材。"""

import hashlib
import math
import os
import time
from collections.abc import Mapping
from dataclasses import dataclass, field
from urllib.parse import quote, urlsplit

import requests
from loguru import logger

from app.config import config
from app.models.llm_provider import get_llm_provider
from app.models.schema import MaterialInfo, VideoAspect
from app.services import generation_progress
from app.services.video_task_download import download_content
from app.utils.request_logging import sanitize_payload, trace_http_call

PROVIDER = "modelflare"
DEFAULT_BASE_URL = "https://modelflare.dev/v1"
DEFAULT_MODEL = "wan3.0-video-prime"
_TRACKING_QUERY = urlsplit(get_llm_provider(PROVIDER).api_key_url).query
DOCS_URL = f"https://docs.modelflare.dev/models/video/?{_TRACKING_QUERY}"
API_KEY_URL = get_llm_provider(PROVIDER).api_key_url


@dataclass(frozen=True)
class VideoModel:
    label: str
    family: str
    seconds: int = 5
    resolution: str = "720p"


# 只列出接受纯文本的模型。采用每个模型明确支持的短片规格，
# 避免用统一的字段或时长下单，导致参数被忽略或触发额外费用。
MODELS = {
    "seedance-2.0-mini": VideoModel("Seedance 2.0 Mini", "seedance", seconds=4, resolution="480p"),
    "seedance-2.0-fast": VideoModel("Seedance 2.0 Fast", "seedance"),
    "seedance-2.0": VideoModel("Seedance 2.0", "seedance"),
    "seedance-2.5": VideoModel("Seedance 2.5", "seedance"),
    "wan3.0-video": VideoModel("Wan 3.0", "wan3"),
    DEFAULT_MODEL: VideoModel("Wan 3.0 Prime", "wan3"),
    "wan2.7-t2v": VideoModel("Wan 2.7", "wan2"),
    "kling-3.0": VideoModel("Kling 3.0", "kling"),
    "kling-3.0-omni": VideoModel("Kling 3.0 Omni", "kling"),
    "kling-3.0-turbo": VideoModel("Kling 3.0 Turbo", "kling_turbo"),
    "kling-o1": VideoModel("Kling O1", "kling"),
    "kling-2.6": VideoModel("Kling 2.6", "kling"),
    "kling-2.5-turbo": VideoModel("Kling 2.5 Turbo", "kling"),
    "MiniMax-H3": VideoModel("MiniMax H3", "minimax", resolution="768P"),
    "happyhorse-1.1-t2v": VideoModel("HappyHorse 1.1", "happyhorse"),
}


class ModelflareVideoError(RuntimeError):
    def __init__(self, message: str, task_id: str = ""):
        super().__init__(message)
        self.task_id = task_id


@dataclass(frozen=True)
class VideoSettings:
    key: str = field(repr=False)
    base_url: str
    model: str
    poll_interval: float
    run_timeout: float

    def charge_signature(self) -> str:
        # 确认绑定账号、端点与模型，避免排队后使用已被其他会话修改的付费配置。
        return hashlib.sha256(
            "\0".join((self.key, self.base_url, self.model)).encode()
        ).hexdigest()


def get_api_key(settings: Mapping | None = None) -> str:
    values = config.app if settings is None else settings
    return (
        str(values.get("modelflare_video_api_key") or "").strip()
        or os.getenv("MODELFLARE_VIDEO_API_KEY", "").strip()
        or str(values.get("modelflare_api_key") or "").strip()
    )


def configured_model(settings: Mapping) -> str:
    return str(settings.get("modelflare_video_model") or "").strip() or DEFAULT_MODEL


def _bounded_seconds(values, key, default, minimum, maximum):
    try:
        seconds = float(values.get(key, default))
    except (TypeError, ValueError, OverflowError):
        return default
    return min(max(seconds, minimum), maximum) if math.isfinite(seconds) else default


def video_settings(settings: Mapping | None = None) -> VideoSettings:
    values = config.app if settings is None else settings
    key = get_api_key(values)
    if not key:
        raise ModelflareVideoError("Modelflare video requires an API key")
    model = configured_model(values)
    if model not in MODELS:
        raise ModelflareVideoError("Unsupported Modelflare text-to-video model")
    base_url = str(values.get("modelflare_video_base_url") or "").strip().rstrip("/")
    base_url = base_url or DEFAULT_BASE_URL
    try:
        parts = urlsplit(base_url)
        valid = (
            parts.scheme in {"http", "https"} and parts.hostname
            and parts.username is None and parts.password is None
            and not (parts.query or parts.fragment)
            and parts.port != 0
        )
    except ValueError:
        valid = False
    if not valid:
        raise ModelflareVideoError("Modelflare video Base URL is invalid")
    return VideoSettings(
        key, base_url, model,
        _bounded_seconds(values, "modelflare_video_poll_interval", 5, 1, 60),
        _bounded_seconds(values, "modelflare_video_run_timeout", 1800, 30, 7200),
    )


def build_payload(model: str, prompt: str, aspect: VideoAspect) -> dict:
    profile = MODELS[model]
    seconds, resolution, ratio = profile.seconds, profile.resolution, aspect.value
    common = {"model": model, "duration": seconds, "resolution": resolution, "ratio": ratio}
    match profile.family:
        case "seedance":
            return {**common, "content": [{"type": "text", "text": prompt}], "generate_audio": False}
        case "minimax":
            return {**common, "content": [{"type": "text", "text": prompt}]}
        case "kling":
            return {
                "model_name": model, "prompt": prompt, "duration": str(seconds),
                "mode": "std", "aspect_ratio": ratio, "sound": "off",
            }
        case "kling_turbo":
            return {
                "model": model, "contents": [{"type": "prompt", "text": prompt}],
                "settings": {"duration": seconds, "resolution": resolution, "aspect_ratio": ratio},
            }
        case _:
            parameters = {"duration": seconds, "resolution": resolution.upper(), "ratio": ratio}
            if profile.family == "wan3":
                parameters["audio"] = False
            if profile.family in {"wan2", "wan3"}:
                parameters["prompt_extend"] = False
            return {"model": model, "input": {"prompt": prompt}, "parameters": parameters}


def _request(method, url, **kwargs):
    verify = config.app.get("tls_verify", True)
    if isinstance(verify, str):
        verify = verify.strip().lower() not in {"false", "0", "off", "no", ""}
    return trace_http_call(
        method, getattr(requests, method.lower()), url, proxies=config.proxy,
        verify=bool(verify), allow_redirects=False, **kwargs,
    )


def _details(body: dict, key: str) -> str:
    error = body.get("error")
    if isinstance(error, dict):
        code, message = error.get("code"), error.get("message")
    else:
        code = body.get("error_code")
        message = body.get("error_message") or error or body.get("message")
    return str(sanitize_payload(" ".join(str(item) for item in (code, message) if item).replace(key, "***")))[:500]


def _json(response) -> dict:
    try:
        result = response.json()
    except (ValueError, TypeError):
        return {}
    return result if isinstance(result, dict) else {}


def _wait(task_id, task_url, headers, settings):
    deadline = time.monotonic() + settings.run_timeout
    failures = 0
    previous_status = ""
    unexpected_statuses = 0
    generation_progress.remote(PROVIDER, task_id)
    while (remaining := deadline - time.monotonic()) > 0:
        timeout = min(30, remaining / 2)
        try:
            with _request("GET", task_url, headers=headers, timeout=(timeout, timeout)) as response:
                status_code = response.status_code
                payload = _json(response)
        except requests.RequestException:
            status_code, payload = 503, {}

        if status_code in {429, 500, 502, 503, 504}:
            failures += 1
            generation_progress.remote(PROVIDER, task_id, retrying=True)
            if failures > 5:
                raise ModelflareVideoError("Modelflare polling failed; check the task in the console", task_id)
        elif status_code != 200:
            raise ModelflareVideoError(
                f"Modelflare task status unavailable: HTTP {status_code} {_details(payload, settings.key)}",
                task_id,
            )
        else:
            failures = 0
            status = str(payload.get("status") or "").strip().lower()
            if status in {"completed", "succeeded"}:
                generation_progress.remote(PROVIDER, task_id, status)
                return
            if status in {"failed", "error", "cancelled", "canceled", "expired"}:
                raise ModelflareVideoError(
                    f"Modelflare video task failed: {_details(payload, settings.key)}", task_id
                )
            if status in {"queued", "in_progress", "pending", "processing", "running"}:
                unexpected_statuses = 0
                generation_progress.remote(PROVIDER, task_id, status)
                if status != previous_status:
                    logger.info(f"Modelflare video task: id={task_id}, status={status}")
                    previous_status = status
            else:
                # 上游可能尚未同步新任务的状态，只继续查询已有任务。
                unexpected_statuses += 1
                generation_progress.remote(PROVIDER, task_id, retrying=True)
                if unexpected_statuses > 5:
                    raise ModelflareVideoError(
                        "Modelflare returned an unknown task status; check the console", task_id
                    )
        time.sleep(min(settings.poll_interval, max(deadline - time.monotonic(), 0)))
    raise ModelflareVideoError("Modelflare video task exceeded the local wait timeout", task_id)


def generate_video(*, search_term, video_aspect, output_dir, settings: VideoSettings) -> MaterialInfo:
    prompt = str(search_term or "").strip()
    if not prompt or len(prompt) > 2000:
        raise ModelflareVideoError("Modelflare video prompt must contain 1–2000 characters")
    try:
        aspect = VideoAspect(video_aspect)
    except ValueError as exc:
        raise ModelflareVideoError("Modelflare video requires an aspect ratio of 16:9, 9:16 or 1:1") from exc
    videos_url = f"{settings.base_url}/videos"
    headers = {"Authorization": f"Bearer {settings.key}"}
    payload = build_payload(settings.model, prompt, aspect)
    generation_progress.submitting(PROVIDER)
    try:
        with _request("POST", videos_url, json=payload, headers=headers, timeout=(30, 90)) as response:
            status_code, body = response.status_code, _json(response)
    except requests.RequestException as exc:
        raise ModelflareVideoError(
            "Modelflare submission returned no response; check the console before retrying"
        ) from exc
    task_id = body.get("id") or body.get("task_id")
    task_id = task_id.strip() if isinstance(task_id, str) else ""
    if task_id in {".", ".."} or settings.key in task_id:
        task_id = ""
    if status_code >= 500 or 300 <= status_code < 400 or status_code == 408:
        detail = _details(body, settings.key)
        raise ModelflareVideoError(
            f"Modelflare submission unconfirmed: HTTP {status_code} {detail}; check the console before retrying",
            task_id,
        )
    if not 200 <= status_code < 300:
        raise ModelflareVideoError(
            f"Modelflare video request rejected: HTTP {status_code} {_details(body, settings.key)}"
        )

    if not task_id:
        raise ModelflareVideoError("Modelflare accepted the request without a task ID; check the console")
    return _fetch_result(settings, task_id, prompt, output_dir)


def _fetch_result(settings: VideoSettings, task_id: str, prompt: str, output_dir) -> MaterialInfo:
    task_url = f"{settings.base_url}/videos/{quote(task_id, safe='')}"
    headers = {"Authorization": f"Bearer {settings.key}"}
    _wait(task_id, task_url, headers, settings)
    try:
        path, duration, width, height = download_content(
            _request, provider=PROVIDER, task_id=task_id, url=f"{task_url}/content",
            headers=headers, output_dir=output_dir,
        )
    except Exception as exc:
        raise ModelflareVideoError(
            f"Modelflare video download or validation failed ({type(exc).__name__}); keep the task ID",
            task_id,
        ) from exc
    return MaterialInfo(
        provider=PROVIDER, url=str(path), duration=int(duration),
        source_info={
            "provider": PROVIDER, "search_term": prompt, "asset_id": task_id,
            "rendition": {"id": settings.model, "width": width, "height": height},
        },
    )
