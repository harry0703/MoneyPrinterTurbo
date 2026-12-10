"""APIMODELS (apimodels.app) asynchronous text-to-video provider.

Submits tasks to POST /v1/video/generations, polls GET /v1/video/generations?task_id=...,
and downloads verified MP4 clips without forwarding API credentials to CDN hosts.
Ambiguous submission responses are never retried automatically.
"""

from __future__ import annotations

from collections.abc import Mapping
import hashlib
import math
import os
from pathlib import Path
import tempfile
import time
from urllib.parse import urljoin, urlsplit

from loguru import logger
import requests

from app.config import config
from app.models.schema import MaterialInfo, VideoAspect
from app.services import material_upload
from app.utils.request_logging import sanitize_payload, trace_http_call

DEFAULT_BASE_URL = "https://api.apimodels.app/v1"
DEFAULT_MODEL = "kling-4.0-flash"
MODELS = {
    DEFAULT_MODEL: {
        "label": "Kling 4.0 Flash (720p + Audio)",
        "seconds": 5,
        "resolution": "720p",
    },
    "kling-4.0": {
        "label": "Kling 4.0 (720p + Audio)",
        "seconds": 5,
        "resolution": "720p",
    },
    "grok-imagine-video-1.5-lite": {
        "label": "Grok Video 1.5 Lite (480p Draft)",
        "seconds": 5,
        "resolution": "480p",
    },
    "happywan": {
        "label": "HappyWan / Wan 4.0 (720P + Audio)",
        "seconds": 5,
        "resolution": "720P",
    },
}
ACTIVE_STATUSES = {"pending", "queued", "in_progress", "running", "processing"}
MAX_DOWNLOAD_BYTES = 512 * 1024 * 1024


class ApimodelsVideoError(RuntimeError):
    def __init__(self, message: str, task_id: str = ""):
        super().__init__(message)
        self.task_id = task_id


class ApimodelsVideoUnconfirmedError(ApimodelsVideoError):
    """Paid submission or remote task state could not be confirmed; never auto-resubmit."""


def get_api_key(settings: Mapping | None = None) -> str:
    values = config.app if settings is None else settings
    return (
        str(values.get("apimodels_video_api_key", "") or "").strip()
        or os.getenv("APIMODELS_VIDEO_API_KEY", "").strip()
        or os.getenv("APIMODELS_API_KEY", "").strip()
    )


def is_enabled(settings: Mapping | None = None) -> bool:
    return bool(get_api_key(settings))


def model_id(settings: Mapping | None = None) -> str:
    values = config.app if settings is None else settings
    value = str(values.get("apimodels_video_model", "") or DEFAULT_MODEL).strip()
    if value not in MODELS:
        raise ApimodelsVideoError(f"Unsupported APIMODELS video model: {value}")
    return value


def _base_url() -> str:
    value = (
        str(config.app.get("apimodels_video_base_url", "") or DEFAULT_BASE_URL)
        .strip()
        .rstrip("/")
    )
    parts = urlsplit(value)
    if (
        parts.scheme not in {"http", "https"}
        or not parts.netloc
        or parts.username
        or parts.password
        or parts.query
        or parts.fragment
    ):
        raise ApimodelsVideoError(
            "APIMODELS Base URL must be an HTTP(S) URL without credentials or query parameters"
        )
    return value


def _setting_seconds(key: str, default: float, minimum: float, maximum: float) -> float:
    try:
        value = float(config.app.get(key, default))
    except (ValueError, TypeError):
        return default
    return min(max(value, minimum), maximum) if math.isfinite(value) else default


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


def _wait(task_id: str, base: str, headers: dict[str, str], secret: str) -> str:
    deadline = time.monotonic() + _setting_seconds(
        "apimodels_video_run_timeout", 1800, 60, 7200
    )
    interval = _setting_seconds("apimodels_video_poll_interval", 5, 1, 60)
    failures = 0
    previous = ""
    while time.monotonic() < deadline:
        remaining = deadline - time.monotonic()
        phase = max(min(remaining / 2, 30), 0.001)
        try:
            response = _request(
                "GET",
                f"{base}/video/generations",
                params={"task_id": task_id},
                headers=headers,
                timeout=(phase, phase),
            )
            if response.status_code in {429, 500, 502, 503, 504}:
                raise requests.HTTPError(f"HTTP {response.status_code}")
            if response.status_code != 200:
                raise ApimodelsVideoUnconfirmedError(
                    f"APIMODELS task status unavailable: HTTP {response.status_code}, {_detail(response, secret)}",
                    task_id,
                )
            body = _json(response, task_id)
        except (requests.RequestException, OSError) as exc:
            failures += 1
            if failures > 5:
                raise ApimodelsVideoUnconfirmedError(
                    "APIMODELS polling failed; keep the task ID and check the console",
                    task_id,
                ) from exc
            time.sleep(min(interval, max(deadline - time.monotonic(), 0)))
            continue

        failures = 0
        data = body.get("data") if isinstance(body.get("data"), dict) else body
        status = str(data.get("state") or data.get("status") or "").strip().lower()
        if status != previous:
            logger.info(f"APIMODELS video task: id={task_id}, state={status}")
            previous = status
        if status in {"completed", "succeeded"}:
            urls = data.get("resultUrls") or []
            if not isinstance(urls, list) or not urls or not str(urls[0]).strip():
                raise ApimodelsVideoError(
                    "APIMODELS task completed without a result URL", task_id
                )
            return str(urls[0]).strip()
        if status in {"failed", "error", "cancelled", "canceled", "expired"}:
            raw_err = data.get("failMsg") or data.get("failCode") or body.get("msg") or ""
            detail = str(
                sanitize_payload(str(raw_err).replace(secret, "***"))
            )[:500]
            raise ApimodelsVideoError(
                f"APIMODELS video task failed (failed tasks are billed $0.00): {detail}",
                task_id,
            )
        if status not in ACTIVE_STATUSES:
            raise ApimodelsVideoUnconfirmedError(
                f"APIMODELS returned an unknown status: {status!r}", task_id
            )
        time.sleep(min(interval, max(deadline - time.monotonic(), 0)))

    raise ApimodelsVideoUnconfirmedError(
        "APIMODELS video is still running after the local wait timeout", task_id
    )


def _download(result_url: str, task_id: str, output_dir: str | Path):
    """Download from public HTTPS storage without sending API credentials."""
    parsed = urlsplit(result_url)
    if parsed.scheme != "https" or not parsed.hostname:
        raise ApimodelsVideoError(
            "APIMODELS result URL must be an HTTPS URL", task_id
        )
    url = result_url
    response = None
    staged = None
    try:
        for _ in range(6):
            response = _request(
                "GET",
                url,
                headers={},
                timeout=(30, 120),
                stream=True,
            )
            if response.status_code not in {301, 302, 303, 307, 308}:
                break
            next_url = urljoin(url, response.headers.get("Location", ""))
            response.close()
            response = None
            if urlsplit(next_url).scheme != "https" or not urlsplit(next_url).hostname:
                raise ValueError("Video download redirected to an invalid URL")
            url = next_url
        else:
            raise ValueError("Too many video download redirects")
        if response.status_code != 200:
            raise ValueError(f"Video download failed: HTTP {response.status_code}")

        Path(output_dir).mkdir(parents=True, exist_ok=True)
        name = hashlib.sha256(task_id.encode()).hexdigest()[:24] + ".mp4"
        destination = Path(output_dir) / f"apimodels-{name}"
        with tempfile.NamedTemporaryFile(
            dir=output_dir, suffix=".part", delete=False
        ) as stream:
            staged = Path(stream.name)
            count = 0
            for chunk in response.iter_content(1024 * 1024):
                count += len(chunk)
                if count > MAX_DOWNLOAD_BYTES:
                    raise ValueError("Video download exceeds 512 MiB")
                stream.write(chunk)
            if count == 0:
                raise ValueError("Video download is empty")

        material_upload._validate_video(str(staged))
        from moviepy import VideoFileClip

        with VideoFileClip(str(staged)) as clip:
            duration = float(clip.duration)
            width, height = clip.size
            if not math.isfinite(duration) or duration < 1:
                raise ValueError("Generated video is shorter than one second")
        staged.replace(destination)
        return destination, duration, width, height
    except ApimodelsVideoError:
        raise
    except Exception as exc:
        raise ApimodelsVideoError(
            f"APIMODELS generated a paid video but download/validation failed ({type(exc).__name__}); keep task ID {task_id} to recover it",
            task_id,
        ) from exc
    finally:
        if response is not None:
            response.close()
        if staged is not None:
            staged.unlink(missing_ok=True)


def generate_video(*, search_term: str, video_aspect: VideoAspect | str, output_dir: str | Path) -> MaterialInfo:
    secret = get_api_key()
    if not secret:
        raise ApimodelsVideoError("APIMODELS video generation requires an API key")
    model = model_id()
    profile = MODELS[model]
    aspect = VideoAspect(video_aspect)
    if aspect not in {VideoAspect.landscape, VideoAspect.portrait}:
        raise ApimodelsVideoError("APIMODELS video supports 16:9 and 9:16")
    term = str(search_term or "").strip()
    if not term or len(term) > 4000:
        raise ApimodelsVideoError("APIMODELS video prompt must contain 1-4000 characters")

    base = _base_url()
    headers = {"Authorization": f"Bearer {secret}"}
    aspect_ratio = "16:9" if aspect == VideoAspect.landscape else "9:16"
    payload = {
        "model": model,
        "prompt": term,
        "duration": int(profile["seconds"]),
        "resolution": str(profile["resolution"]),
        "aspect_ratio": aspect_ratio,
    }

    try:
        response = _request(
            "POST",
            f"{base}/video/generations",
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
            f"APIMODELS video request rejected: HTTP {response.status_code}, {_detail(response, secret)}"
        )

    body = _json(response)
    code = body.get("code")
    if code is not None and int(code) >= 400:
        raise ApimodelsVideoError(
            f"APIMODELS video request rejected: {_detail(response, secret)}"
        )
    data = body.get("data") if isinstance(body.get("data"), dict) else body
    task_id = str(data.get("taskId") or data.get("task_id") or data.get("id") or "").strip()
    if not task_id:
        raise ApimodelsVideoUnconfirmedError(
            "APIMODELS accepted the submission without a task ID; check the console"
        )

    logger.info(f"APIMODELS paid video task created: id={task_id}, model={model}")
    result_url = _wait(task_id, base, headers, secret)
    path, duration, width, height = _download(result_url, task_id, output_dir)
    return MaterialInfo(
        provider="apimodels",
        url=str(path),
        duration=int(duration),
        source_info={
            "provider": "apimodels",
            "search_term": term,
            "asset_id": task_id,
            "rendition": {"id": model, "width": width, "height": height},
        },
    )
