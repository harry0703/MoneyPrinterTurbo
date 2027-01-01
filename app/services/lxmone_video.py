"""Generate text-to-video materials through the lxmone.xyz async video API."""

import hashlib
import math
import os
import re
import time
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from urllib.parse import urlsplit

import requests
from loguru import logger

from app.config import config
from app.models.schema import MaterialInfo, VideoAspect
from app.services import generation_progress
from app.services.video_task_download import download_content
from app.utils.request_logging import sanitize_payload, trace_http_call

PROVIDER = "lxmone"
DEFAULT_BASE_URL = "https://lxmone.xyz/v1"
API_KEY_URL = "https://lxmone.xyz/docs/"
DOCS_URL = "https://lxmone.xyz/docs/"
MODELS_URL = "https://lxmone.xyz/models/seedance-2-6-api"
DEFAULT_MODEL = "seedance-2.6-flash"
MAX_PROMPT_LENGTH = 5000
MAX_POLL_FAILURES = 6
_ACTIVE_STATUSES = frozenset({
    "queued", "pending", "in_progress", "processing", "running", "submitted",
})
_SUCCESS_STATUSES = frozenset({"completed", "succeeded"})
_FAILED_STATUSES = frozenset({
    "failed", "unverified", "error", "cancelled", "canceled", "expired", "rejected",
})
_TASK_ID_RE = re.compile(r"[A-Za-z0-9_-]{1,128}")


@dataclass(frozen=True)
class VideoModel:
    label: str
    seconds: int
    resolution: str


MODELS = {
    DEFAULT_MODEL: VideoModel("Seedance 2.6 Flash", 5, "720p"),
    "seedance-2.6": VideoModel("Seedance 2.6", 5, "720p"),
    "seedance-2.6-flash-t": VideoModel("Seedance 2.6 Flash T", 5, "720p"),
    "wan3.0-fixed": VideoModel("Wan 3.0", 5, "720p"),
    "kling-4.5-preview": VideoModel("Kling 4.5 Preview", 5, "720p"),
    "minimax-h3-15s": VideoModel("MiniMax H3 15s", 15, "768p"),
    "minimax-h3-30s": VideoModel("MiniMax H3 30s", 30, "768p"),
}


class LxmoneVideoError(RuntimeError):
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
        raw = f"{self.key}\0{self.base_url}\0{self.model}".encode()
        return hashlib.sha256(raw).hexdigest()


def get_api_key(settings=None) -> str:
    values = config.app if settings is None else settings
    return (
        str(values.get("lxmone_api_key") or "").strip()
        or os.getenv("LXMONE_API_KEY", "").strip()
    )


def configured_base_url(settings=None) -> str:
    values = config.app if settings is None else settings
    raw = str(values.get("lxmone_base_url") or "").strip() or DEFAULT_BASE_URL
    normalized = raw.rstrip("/")
    parts = urlsplit(normalized)
    if parts.scheme != "https" or not parts.hostname or parts.username or parts.password:
        raise LxmoneVideoError(
            "lxmone.xyz base URL must be a valid HTTPS URL without embedded credentials"
        )
    return normalized


def configured_model(settings) -> str:
    return str(settings.get("lxmone_video_model") or "").strip() or DEFAULT_MODEL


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
        raise LxmoneVideoError("lxmone.xyz video generation requires an API key")
    base_url = configured_base_url(values)
    model = configured_model(values)
    if model not in MODELS:
        raise LxmoneVideoError("Unsupported lxmone.xyz text-to-video model")
    return VideoSettings(
        key=key,
        base_url=base_url,
        model=model,
        poll_interval=_seconds(values, "lxmone_video_poll_interval", 5, 2, 60),
        run_timeout=_seconds(values, "lxmone_video_run_timeout", 1800, 30, 7200),
    )


def build_payload(model: str, prompt: str, aspect: VideoAspect) -> dict:
    profile = MODELS[model]
    return {
        "model": model,
        "prompt": prompt,
        "aspect_ratio": aspect.value,
        "seconds": int(profile.seconds),
    }


def prepare_prompt(search_term) -> str:
    prompt = str(search_term or "").strip()
    if not prompt or len(prompt) > MAX_PROMPT_LENGTH:
        raise LxmoneVideoError(
            f"lxmone.xyz video prompt must contain 1–{MAX_PROMPT_LENGTH} characters"
        )
    return prompt


def _no_netrc_auth(request):
    """Suppress implicit .netrc Basic Auth on API and third-party CDN requests."""
    return request


def _request(method, url, **kwargs):
    verify = config.app.get("tls_verify", True)
    if isinstance(verify, str):
        verify = verify.strip().lower() not in {"false", "0", "off", "no", ""}
    return trace_http_call(
        method,
        getattr(requests, method.lower()),
        url,
        proxies=config.proxy,
        verify=bool(verify),
        allow_redirects=False,
        auth=_no_netrc_auth,
        **kwargs,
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
        parts.extend([error.get("code"), error.get("message")])
    elif isinstance(error, str):
        parts.append(error)
    for field_name in ("code", "message", "error_code", "error_message", "reason"):
        value = body.get(field_name)
        if value and value not in parts:
            parts.append(value)
    message = " ".join(str(item) for item in parts if item)
    if key:
        message = message.replace(key, "***")
    message = message.replace("$", "USD ")
    return str(sanitize_payload(message))[:500]


def _headers(settings: VideoSettings) -> dict[str, str]:
    return {"Authorization": f"Bearer {settings.key}"}


def _positive_seconds(value) -> float:
    try:
        seconds = float(value)
    except (TypeError, ValueError, OverflowError):
        return 0.0
    return seconds if math.isfinite(seconds) and seconds > 0 else 0.0


def _parse_retry_after(header_value) -> float:
    if header_value is None:
        return 0.0
    seconds = _positive_seconds(header_value)
    if seconds > 0:
        return seconds
    try:
        retry_at = parsedate_to_datetime(str(header_value))
    except (TypeError, ValueError, OverflowError):
        return 0.0
    if retry_at.tzinfo is None:
        retry_at = retry_at.replace(tzinfo=timezone.utc)
    delta = (retry_at - datetime.now(timezone.utc)).total_seconds()
    return delta if math.isfinite(delta) and delta > 0 else 0.0


def _extract_task_id(body: dict) -> str:
    data = _object(body.get("data"))
    for candidate in (body.get("id"), body.get("task_id"), data.get("id"), data.get("task_id")):
        if isinstance(candidate, str) and candidate:
            return candidate
    return ""


def _submit(payload: dict, settings: VideoSettings) -> tuple[str, dict]:
    # Single-attempt billable POST with Idempotency-Key and allow_redirects=False.
    # Never auto-retry on network errors, 408, 409, 3xx, or 5xx to prevent duplicate charges.
    idempotency_key = f"mpt-{uuid.uuid4().hex}"
    headers = {**_headers(settings), "Idempotency-Key": idempotency_key}
    url = f"{settings.base_url}/videos"
    logger.info(
        f"lxmone.xyz video submission: model={settings.model}, idempotency_key={idempotency_key}"
    )
    try:
        with _request("POST", url, json=payload, headers=headers, timeout=(15, 60)) as response:
            status_code, body = response.status_code, _json(response)
    except requests.RequestException:
        status_code, body = 0, {}
    detail = _details(body, settings.key)
    if status_code in {0, 408, 409} or 300 <= status_code < 400 or status_code >= 500:
        raise LxmoneVideoError(
            f"lxmone.xyz submission unconfirmed: HTTP {status_code or 'no response'} {detail}; "
            f"check your lxmone.xyz task history before retrying "
            f"(idempotency key {idempotency_key})"
        )
    if status_code not in {200, 201, 202}:
        raise LxmoneVideoError(
            f"lxmone.xyz video request rejected: HTTP {status_code} {detail}"
        )
    task_id = _extract_task_id(body)
    if not _TASK_ID_RE.fullmatch(task_id) or settings.key in task_id:
        raise LxmoneVideoError(
            "lxmone.xyz accepted the request without a valid task ID; "
            f"check your lxmone.xyz task history before retrying "
            f"(idempotency key {idempotency_key})"
        )
    return task_id, body


def _poll_backoff(settings: VideoSettings, attempt: int, retry_after: float = 0.0) -> float:
    exponential = min(settings.poll_interval * (2 ** min(max(attempt - 1, 0), 4)), 60.0)
    return max(settings.poll_interval, exponential, retry_after)


def _wait(task_id: str, settings: VideoSettings, initial_body: dict | None = None) -> dict:
    if isinstance(initial_body, dict):
        initial_payload = (
            initial_body
            if isinstance(initial_body.get("status"), str)
            else _object(initial_body.get("data"))
        )
        initial_status = initial_payload.get("status")
        if isinstance(initial_status, str):
            norm = initial_status.strip().lower()
            if norm in _SUCCESS_STATUSES:
                generation_progress.remote(PROVIDER, task_id, norm)
                return initial_payload
            if norm in _FAILED_STATUSES:
                raise LxmoneVideoError(
                    f"lxmone.xyz video generation {norm}: {_details(initial_payload, settings.key)}",
                    task_id,
                )

    status_url = f"{settings.base_url}/videos/{task_id}"
    deadline = time.monotonic() + settings.run_timeout
    failures = 0
    backoff_attempts = 0
    previous_status = ""
    generation_progress.remote(PROVIDER, task_id)

    while (remaining := deadline - time.monotonic()) > 0:
        timeout = min(30.0, max(remaining / 2.0, 1.0))
        retry_after = 0.0
        try:
            with _request(
                "GET", status_url, headers=_headers(settings), timeout=(timeout, timeout)
            ) as response:
                status_code, body = response.status_code, _json(response)
                if status_code in {409, 429}:
                    retry_after = max(
                        _parse_retry_after(response.headers.get("Retry-After")),
                        _positive_seconds(_object(body.get("error")).get("retry_after_seconds")),
                        _positive_seconds(body.get("retry_after")),
                    )
        except requests.RequestException:
            status_code, body = 0, {}

        if status_code in {409, 429}:
            backoff_attempts += 1
            generation_progress.remote(PROVIDER, task_id, retrying=True)
            wait = _poll_backoff(settings, backoff_attempts, retry_after=retry_after)
            time.sleep(min(wait, max(deadline - time.monotonic(), 0.0)))
            continue

        if status_code in {0, 408, 500, 502, 503, 504}:
            failures += 1
            generation_progress.remote(PROVIDER, task_id, retrying=True)
            if failures > MAX_POLL_FAILURES:
                raise LxmoneVideoError(
                    f"lxmone.xyz polling failed (HTTP {status_code or 'no response'})",
                    task_id,
                )
            wait = _poll_backoff(settings, failures)
            time.sleep(min(wait, max(deadline - time.monotonic(), 0.0)))
            continue

        if status_code != 200:
            raise LxmoneVideoError(
                f"lxmone.xyz task status unavailable: HTTP {status_code} "
                f"{_details(body, settings.key)}",
                task_id,
            )

        failures = 0
        backoff_attempts = 0
        payload = body if "status" in body else _object(body.get("data"))
        status = payload.get("status")
        if not isinstance(status, str) or not status.strip():
            raise LxmoneVideoError("lxmone.xyz returned an invalid task status", task_id)
        status_norm = status.strip().lower()
        if status_norm in _SUCCESS_STATUSES:
            generation_progress.remote(PROVIDER, task_id, status_norm)
            return payload
        if status_norm in _FAILED_STATUSES:
            raise LxmoneVideoError(
                f"lxmone.xyz video generation {status_norm}: {_details(payload, settings.key)}",
                task_id,
            )
        if status_norm not in _ACTIVE_STATUSES:
            raise LxmoneVideoError(
                f"lxmone.xyz returned an unknown task status: {status_norm}", task_id
            )
        generation_progress.remote(PROVIDER, task_id, status_norm)
        if status_norm != previous_status:
            logger.info(f"lxmone.xyz video task: id={task_id}, status={status_norm}")
            previous_status = status_norm
        time.sleep(min(settings.poll_interval, max(deadline - time.monotonic(), 0.0)))

    raise LxmoneVideoError(
        "lxmone.xyz video generation exceeded the local wait timeout", task_id
    )


def _resolve_download(result_body: dict, task_id: str, settings: VideoSettings) -> tuple[str, dict[str, str]]:
    """Resolve finished video URL and appropriate headers.

    Third-party CDN URLs (`video_url` / `metadata.direct_url`) NEVER receive
    the `Authorization` header. Only the same-origin `/videos/{task_id}/content`
    fallback sends Bearer auth on hop 0, and `download_content` strips headers
    on any redirect hop.
    """
    video_url = result_body.get("video_url")
    if isinstance(video_url, str) and video_url.strip():
        return video_url.strip(), {}
    metadata = _object(result_body.get("metadata"))
    direct_url = metadata.get("direct_url")
    if isinstance(direct_url, str) and direct_url.strip():
        return direct_url.strip(), {}
    return f"{settings.base_url}/videos/{task_id}/content", _headers(settings)


def _download_request(method, url, **kwargs):
    parts = urlsplit(url)
    if parts.scheme != "https" or not parts.hostname or parts.username or parts.password:
        raise ValueError("lxmone.xyz returned an invalid video URL")
    return _request(method, url, **kwargs)


def generate_video(*, search_term, video_aspect, output_dir, settings: VideoSettings) -> MaterialInfo:
    prompt = prepare_prompt(search_term)
    try:
        aspect = VideoAspect(video_aspect)
    except ValueError:
        raise LxmoneVideoError(
            "lxmone.xyz video requires an aspect ratio of 16:9, 9:16 or 1:1"
        ) from None
    generation_progress.submitting(PROVIDER)
    task_id, initial_body = _submit(build_payload(settings.model, prompt, aspect), settings)
    result_body = _wait(task_id, settings, initial_body=initial_body)
    download_url, download_headers = _resolve_download(result_body, task_id, settings)
    try:
        path, duration, width, height = download_content(
            _download_request,
            provider=PROVIDER,
            task_id=task_id,
            url=download_url,
            headers=download_headers,
            output_dir=output_dir,
        )
    except Exception as exc:
        raise LxmoneVideoError(
            f"lxmone.xyz video download or validation failed ({type(exc).__name__}); "
            f"keep the task ID: {task_id}",
            task_id,
        ) from None
    return MaterialInfo(
        provider=PROVIDER,
        url=str(path),
        duration=duration,
        source_info={
            "provider": PROVIDER,
            "search_term": prompt,
            "asset_id": task_id,
            "rendition": {"id": settings.model, "width": width, "height": height},
        },
    )
