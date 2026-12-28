"""APIMODELS (apimodels.app) asynchronous text-to-video provider.

Submits tasks to POST /v1/video/generations, polls GET /v1/video/generations?task_id=...,
and downloads verified MP4 clips without forwarding API credentials to storage hosts.
Ambiguous submission responses are never retried automatically.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
import hashlib
import math
import os
from pathlib import Path
import time
from urllib.parse import urlsplit

from loguru import logger
import requests

from app.config import config
from app.models.schema import MaterialInfo, VideoAspect
from app.services import generation_progress
from app.services.video_task_download import download_content
from app.utils.request_logging import sanitize_payload, trace_http_call

PROVIDER = "apimodels"
DEFAULT_BASE_URL = "https://api.apimodels.app/v1"
API_KEY_URL = "https://apimodels.app/console/api-keys"
DOCS_URL = "https://apimodels.app/docs/video"
MODELS_URL = "https://apimodels.app/access/kling-api-pricing"
DEFAULT_MODEL = "kling-4.0-flash"
MAX_PROMPT_LENGTH = 4000
ACTIVE_STATUSES = {"pending", "queued", "in_progress", "running", "processing"}
FAILED_STATUSES = {"failed", "error", "cancelled", "canceled", "expired"}


@dataclass(frozen=True)
class VideoModel:
    label: str
    seconds: int
    resolution: str


MODELS = {
    DEFAULT_MODEL: VideoModel("Kling 4.0 Flash (720p + Audio)", 5, "720p"),
    "kling-4.0": VideoModel("Kling 4.0 (720p + Audio)", 5, "720p"),
    "grok-imagine-video-1.5-lite": VideoModel("Grok Video 1.5 Lite (480p Draft)", 5, "480p"),
    "happywan": VideoModel("HappyWan / Wan 4.0 (720P + Audio)", 5, "720P"),
}


class ApimodelsVideoError(RuntimeError):
    def __init__(self, message: str, task_id: str = ""):
        super().__init__(message)
        self.task_id = task_id


class ApimodelsVideoUnconfirmedError(ApimodelsVideoError):
    """Paid submission or remote task state could not be confirmed; never auto-resubmit."""


@dataclass(frozen=True)
class VideoSettings:
    key: str = field(repr=False)
    base_url: str
    model: str
    poll_interval: float
    run_timeout: float

    def charge_signature(self) -> str:
        return hashlib.sha256(
            "\0".join((self.key, self.base_url, self.model)).encode()
        ).hexdigest()


def get_api_key(settings: Mapping | None = None) -> str:
    values = config.app if settings is None else settings
    return (
        str(values.get("apimodels_video_api_key", "") or "").strip()
        or os.getenv("APIMODELS_VIDEO_API_KEY", "").strip()
        or os.getenv("APIMODELS_API_KEY", "").strip()
    )


def is_enabled(settings: Mapping | None = None) -> bool:
    return bool(get_api_key(settings))


def configured_model(settings: Mapping | None = None) -> str:
    values = config.app if settings is None else settings
    return str(values.get("apimodels_video_model", "") or "").strip() or DEFAULT_MODEL


def model_id(settings: Mapping | None = None) -> str:
    value = configured_model(settings)
    if value not in MODELS:
        raise ApimodelsVideoError("Unsupported APIMODELS text-to-video model")
    return value


def _validate_base_url(raw_value: str) -> str:
    base_url = str(raw_value or "").strip().rstrip("/") or DEFAULT_BASE_URL
    try:
        parts = urlsplit(base_url)
        valid = (
            parts.scheme in {"http", "https"}
            and bool(parts.hostname)
            and parts.username is None
            and parts.password is None
            and not (parts.query or parts.fragment)
            and parts.port != 0
        )
    except ValueError:
        valid = False
    if not valid:
        raise ApimodelsVideoError(
            "APIMODELS Base URL must be an HTTP(S) URL without credentials or query parameters"
        )
    return base_url


def _seconds(values: Mapping, key: str, default: float, minimum: float, maximum: float) -> float:
    try:
        value = float(values.get(key, default))
    except (ValueError, TypeError, OverflowError):
        return default
    return min(max(value, minimum), maximum) if math.isfinite(value) else default


def video_settings(settings: Mapping | None = None) -> VideoSettings:
    values = config.app if settings is None else settings
    key = get_api_key(values)
    if not key:
        raise ApimodelsVideoError("APIMODELS video generation requires an API key")
    model = model_id(values)
    base_url = _validate_base_url(str(values.get("apimodels_video_base_url", "") or ""))
    return VideoSettings(
        key=key,
        base_url=base_url,
        model=model,
        poll_interval=_seconds(values, "apimodels_video_poll_interval", 5, 1, 60),
        run_timeout=_seconds(values, "apimodels_video_run_timeout", 1800, 60, 7200),
    )


def validate_aspect(video_aspect: VideoAspect | str) -> VideoAspect:
    try:
        aspect = VideoAspect(video_aspect)
    except ValueError:
        raise ApimodelsVideoError("APIMODELS video supports 16:9 and 9:16") from None
    if aspect not in {VideoAspect.landscape, VideoAspect.portrait}:
        raise ApimodelsVideoError("APIMODELS video supports 16:9 and 9:16")
    return aspect


def prepare_prompt(search_term: str | None) -> str:
    term = str(search_term or "").strip()
    if not term or len(term) > MAX_PROMPT_LENGTH:
        raise ApimodelsVideoError(
            f"APIMODELS video prompt must contain 1-{MAX_PROMPT_LENGTH} characters"
        )
    return term


def _no_netrc_auth(request):
    return request


def _request(method: str, url: str, **kwargs):
    verify = config.app.get("tls_verify", True)
    if isinstance(verify, str):
        verify = verify.lower().strip() not in {"false", "0", "off", "no", ""}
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


def _detail(response, secret: str) -> str:
    try:
        body = response.json()
        if isinstance(body, dict):
            err = body.get("msg") or body.get("error") or body.get("message") or ""
            if isinstance(err, dict):
                text = err.get("message", "") or str(err)
            else:
                text = str(err)
        else:
            text = ""
    except (ValueError, TypeError):
        text = ""
    return str(sanitize_payload(str(text).replace(secret, "***")))[:500]


def _json(response, task_id: str = "") -> dict:
    try:
        body = response.json()
        if not isinstance(body, dict):
            raise ValueError()
        return body
    except (ValueError, TypeError) as exc:
        raise ApimodelsVideoUnconfirmedError(
            "APIMODELS returned an unreadable task response", task_id
        ) from exc


def _wait(task_id: str, settings: VideoSettings) -> str:
    deadline = time.monotonic() + settings.run_timeout
    headers = {"Authorization": f"Bearer {settings.key}"}
    failures = 0
    previous = ""
    generation_progress.remote(PROVIDER, task_id)
    while (remaining := deadline - time.monotonic()) > 0:
        phase = max(min(remaining / 2, 30), 0.001)
        response = None
        try:
            response = _request(
                "GET",
                f"{settings.base_url}/video/generations",
                params={"task_id": task_id},
                headers=headers,
                timeout=(phase, phase),
            )
            if response.status_code in {408, 429, 500, 502, 503, 504}:
                raise requests.HTTPError(f"HTTP {response.status_code}")
            if response.status_code != 200:
                raise ApimodelsVideoUnconfirmedError(
                    f"APIMODELS task status unavailable: HTTP {response.status_code}, {_detail(response, settings.key)}",
                    task_id,
                )
            body = _json(response, task_id)
        except (requests.RequestException, OSError) as exc:
            failures += 1
            generation_progress.remote(PROVIDER, task_id, retrying=True)
            if failures > 5:
                raise ApimodelsVideoUnconfirmedError(
                    "APIMODELS polling failed; keep the task ID and check the console",
                    task_id,
                ) from exc
            time.sleep(min(settings.poll_interval, max(deadline - time.monotonic(), 0)))
            continue
        finally:
            if response is not None:
                response.close()

        failures = 0
        data = body.get("data") if isinstance(body.get("data"), dict) else body
        status = str(data.get("state") or data.get("status") or "").strip().lower()
        if status != previous:
            logger.info(f"APIMODELS video task: id={task_id}, state={status}")
            previous = status
        if status in {"completed", "succeeded"}:
            generation_progress.remote(PROVIDER, task_id, status)
            urls = data.get("resultUrls") or []
            if not isinstance(urls, list) or not urls or not str(urls[0]).strip():
                raise ApimodelsVideoError(
                    "APIMODELS task completed without a result URL", task_id
                )
            return str(urls[0]).strip()
        if status in FAILED_STATUSES:
            raw_err = data.get("failMsg") or data.get("failCode") or body.get("msg") or ""
            detail = str(
                sanitize_payload(str(raw_err).replace(settings.key, "***"))
            )[:500]
            raise ApimodelsVideoError(
                f"APIMODELS video task failed (failed tasks are billed $0.00): {detail}",
                task_id,
            )
        if status not in ACTIVE_STATUSES:
            raise ApimodelsVideoUnconfirmedError(
                f"APIMODELS returned an unknown status: {status!r}", task_id
            )
        generation_progress.remote(PROVIDER, task_id, status)
        time.sleep(min(settings.poll_interval, max(deadline - time.monotonic(), 0)))

    raise ApimodelsVideoUnconfirmedError(
        "APIMODELS video is still running after the local wait timeout", task_id
    )


def _download_request(method: str, url: str, **kwargs):
    parts = urlsplit(url)
    if parts.scheme != "https" or not parts.hostname or parts.username or parts.password:
        raise ApimodelsVideoError("APIMODELS result URL must be an HTTPS URL")
    return _request(method, url, **kwargs)


def generate_video(
    *,
    search_term: str,
    video_aspect: VideoAspect | str,
    output_dir: str | Path,
    settings: VideoSettings | None = None,
) -> MaterialInfo:
    effective = video_settings() if settings is None else settings
    profile = MODELS[effective.model]
    aspect = validate_aspect(video_aspect)
    term = prepare_prompt(search_term)

    headers = {"Authorization": f"Bearer {effective.key}"}
    aspect_ratio = "16:9" if aspect == VideoAspect.landscape else "9:16"
    payload = {
        "model": effective.model,
        "prompt": term,
        "duration": int(profile.seconds),
        "resolution": str(profile.resolution),
        "aspect_ratio": aspect_ratio,
    }

    generation_progress.submitting(PROVIDER)
    response = None
    try:
        try:
            response = _request(
                "POST",
                f"{effective.base_url}/video/generations",
                json=payload,
                headers=headers,
                timeout=(30, 90),
            )
        except requests.RequestException as exc:
            raise ApimodelsVideoUnconfirmedError(
                "APIMODELS submission returned no response; a paid task may already exist. Check the console before retrying."
            ) from exc

        if response.status_code >= 500 or 300 <= response.status_code < 400:
            raise ApimodelsVideoUnconfirmedError(
                f"APIMODELS submission unconfirmed: HTTP {response.status_code}; do not resubmit automatically"
            )
        if not 200 <= response.status_code < 300:
            raise ApimodelsVideoError(
                f"APIMODELS video request rejected: HTTP {response.status_code}, {_detail(response, effective.key)}"
            )

        body = _json(response)
        code = body.get("code")
        if code is not None and int(code) >= 400:
            raise ApimodelsVideoError(
                f"APIMODELS video request rejected: {_detail(response, effective.key)}"
            )
    finally:
        if response is not None:
            response.close()

    data = body.get("data") if isinstance(body.get("data"), dict) else body
    task_id = str(data.get("taskId") or data.get("task_id") or data.get("id") or "").strip()
    if not task_id:
        raise ApimodelsVideoUnconfirmedError(
            "APIMODELS accepted the submission without a task ID; check the console"
        )

    logger.info(f"APIMODELS paid video task created: id={task_id}, model={effective.model}")
    result_url = _wait(task_id, effective)
    try:
        path, duration, width, height = download_content(
            _download_request,
            provider=PROVIDER,
            task_id=task_id,
            url=result_url,
            headers={},
            output_dir=output_dir,
        )
    except ApimodelsVideoError as exc:
        raise ApimodelsVideoError(str(exc), task_id) from None
    except Exception as exc:
        raise ApimodelsVideoError(
            f"APIMODELS generated a paid video but download/validation failed ({type(exc).__name__}); keep task ID {task_id} to recover it",
            task_id,
        ) from exc

    return MaterialInfo(
        provider=PROVIDER,
        url=str(path),
        duration=duration,
        source_info={
            "provider": PROVIDER,
            "search_term": term,
            "asset_id": task_id,
            "rendition": {"id": effective.model, "width": width, "height": height},
        },
    )
