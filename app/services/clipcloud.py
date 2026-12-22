"""ClipCloud text-to-image client for the ``clipcloud_image`` material source.

ClipCloud is a text-to-image service by ClipLabs that runs on its own servers.
One image is made per script segment and turned into a clip like the other
image sources.  Each ClipCloud key gets 25 free images a day; after that images
are paid from the key's balance.

A generation is billed once it is accepted, so the protocol follows the MuAPI
client: a submission that may have been accepted is never sent again, while a
``429`` (nothing was started) waits and submits again.  Status checks are free
and are retried.  Images blocked by the content filter are not charged; the
segment is skipped and the next one is tried.
"""

from __future__ import annotations

import math
import os
import time
from collections.abc import Mapping
from typing import Any
from urllib.parse import quote, quote_plus

import requests
from loguru import logger

from app.config import config
from app.models.schema import VideoAspect
from app.services import generation_progress
from app.utils.request_logging import trace_http_call


BASE_URL = "https://clipcloud.clipai.pro"
USER_AGENT = "MoneyPrinterTurbo-clipcloud/1.0"

# Prices are quoted in ClipCloud credits.
CREDIT_USD = 0.0025

# Style name -> image size.  The style sets the look, the size and the price.
STYLES: dict[str, tuple[int, int]] = {
    "lowquality": (512, 512),
    "standard-512": (512, 512),
    "standard": (1024, 1024),
    "smallHQ": (512, 512),
    "HD-HQ": (1024, 1024),
    "HQ-512-768-v": (512, 768),
    "HQ-640-1024-v": (640, 1024),
    "FullHD-HQ-v": (1024, 1536),
    "HQ-1024-1920-v": (1024, 1920),
    "HQ-768-512-h": (768, 512),
    "HQ-832-448-h": (832, 448),
    "HQ-832-640-h": (832, 640),
    "HQ-1024-640-h": (1024, 640),
    "HQ-1200-640-h": (1216, 640),
    "HQ-1280-720-h": (1280, 768),
    "FullHD-HQ-h": (1536, 1024),
    "HQ-1920-1024-h": (1920, 1024),
    "HQ-4K-h": (3840, 2048),
    "standard-2": (1280, 832),
    "standard-2-FullHD": (1536, 1024),
    "photorealistic-1": (1280, 1024),
    "photo-horizontal": (2560, 1408),
    "photo-portrait": (896, 1152),
    "anime": (1024, 1024),
    "graffiti": (1216, 832),
    "illustration": (1024, 1024),
    "oldphoto": (1024, 1024),
    "baroque": (1024, 1024),
    "aquarelle": (1024, 1024),
    "pixel-art": (1024, 1024),
    "pop-art-512": (512, 512),
    "pop-art": (1024, 1024),
    "neon-lines": (1152, 896),
    "neon-noir": (1024, 1024),
    "tilt-shift": (1024, 1024),
}
# An empty clipcloud_style picks a style that matches the video frame.
DEFAULT_STYLES = {
    VideoAspect.portrait: "FullHD-HQ-v",
    VideoAspect.landscape: "FullHD-HQ-h",
    VideoAspect.square: "HD-HQ",
}
DEFAULT_NEGATIVE_PROMPT = "text, letters, watermark, logo"
MAX_PROMPT_LENGTH = 2000

# ClipCloud asks integrations to check a generation about every 30 seconds.
DEFAULT_POLL_INTERVAL_SECONDS = 30.0
DEFAULT_RUN_TIMEOUT_SECONDS = 1800.0
SUBMIT_TIMEOUT = (30, 60)
QUOTE_TIMEOUT = (5, 10)
MAX_POLL_RETRIES = 5
MAX_SUBMIT_BUSY_RETRIES = 3
DEFAULT_BUSY_RETRY_SECONDS = 10.0
MAX_BUSY_RETRY_SECONDS = 60.0
IMAGE_DOWNLOAD_ATTEMPTS = 3
MAX_IMAGE_BYTES = 25 * 1024 * 1024
RETRY_BASE_SECONDS = 1.0
MAX_ERROR_TEXT_LENGTH = 500
RETRYABLE_STATUS_CODES = frozenset({429, 500, 502, 503, 504})
ACTIVE_STATUSES = frozenset({"", "in_progress", "queued", "pending", "processing"})


class ClipCloudError(RuntimeError):
    """Configuration, request or response error; keeps the creation ID if known."""

    def __init__(self, message: str, task_id: str = ""):
        super().__init__(message)
        self.task_id = task_id


class ClipCloudUnconfirmedTaskError(ClipCloudError):
    """The generation may exist (and be billed), but its result is unknown."""


class ClipCloudBalanceError(ClipCloudError):
    """The key has no paid balance and no free images left for today."""


def get_api_key(settings: Mapping[str, Any] | None = None) -> str:
    """Read the dedicated ClipCloud key, then the provider-specific environment key."""
    settings = config.app if settings is None else settings
    configured = str(settings.get("clipcloud_api_key", "") or "").strip()
    return configured or os.getenv("CLIPCLOUD_API_KEY", "").strip()


def is_enabled(settings: Mapping[str, Any] | None = None) -> bool:
    return bool(get_api_key(settings))


def style_for(
    video_aspect: VideoAspect = VideoAspect.portrait,
    settings: Mapping[str, Any] | None = None,
) -> str:
    """The configured style, or the default style for the video frame."""
    settings = config.app if settings is None else settings
    style = str(settings.get("clipcloud_style", "") or "").strip()
    if not style:
        try:
            return DEFAULT_STYLES[VideoAspect(video_aspect)]
        except (TypeError, ValueError):
            return DEFAULT_STYLES[VideoAspect.portrait]
    if style not in STYLES:
        raise ClipCloudError(
            f"Unsupported ClipCloud style: {style}. Supported styles: {', '.join(STYLES)}"
        )
    return style


def _negative_prompt() -> str:
    value = config.app.get("clipcloud_negative_prompt", DEFAULT_NEGATIVE_PROMPT)
    return str(DEFAULT_NEGATIVE_PROMPT if value is None else value).strip()


def _config_bool(key: str, default: bool) -> bool:
    value = config.app.get(key, default)
    if isinstance(value, str):
        return value.strip().lower() not in {"0", "false", "no", "off", ""}
    return bool(value)


def _bounded_float(key: str, default: float, minimum: float, maximum: float) -> float:
    try:
        value = float(config.app.get(key, default))
    except (TypeError, ValueError):
        return default
    if not math.isfinite(value):
        return default
    return min(max(value, minimum), maximum)


def _tls_verify() -> bool:
    return _config_bool("tls_verify", True)


def _status_code(response: Any) -> int:
    try:
        return int(getattr(response, "status_code", 200))
    except (TypeError, ValueError):
        return 200


def _redact_secret(value: Any, secret: str) -> str:
    text = str(value or "")
    if secret:
        text = text.replace(secret, "***")
        encoded = quote_plus(secret)
        if encoded != secret:
            text = text.replace(encoded, "***")
    for proxy_url in config.proxy.values():
        proxy_secret = str(proxy_url or "")
        if proxy_secret:
            text = text.replace(proxy_secret, "***")
    return text[:MAX_ERROR_TEXT_LENGTH]


def _response_error(response: Any, api_key: str) -> str:
    try:
        payload = response.json()
    except Exception:
        return f"HTTP {_status_code(response)}"
    if not isinstance(payload, dict):
        return f"HTTP {_status_code(response)}"
    detail = payload.get("message") or payload.get("error")
    return _redact_secret(detail or f"HTTP {_status_code(response)}", api_key)


def _retry_after_seconds(response: Any, default: float) -> float:
    headers = getattr(response, "headers", None) or {}
    value = headers.get("Retry-After") if hasattr(headers, "get") else None
    try:
        seconds = float(value)
    except (TypeError, ValueError):
        return default
    return seconds if math.isfinite(seconds) and seconds >= 0 else default


def _is_retryable_error(error: Exception) -> bool:
    if isinstance(
        error,
        (
            requests.exceptions.ConnectionError,
            requests.exceptions.Timeout,
            requests.exceptions.ChunkedEncodingError,
        ),
    ):
        return True
    response = getattr(error, "response", None)
    return response is not None and _status_code(response) in RETRYABLE_STATUS_CODES


def _headers(api_key: str) -> dict[str, str]:
    return {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
        "User-Agent": USER_AGENT,
    }


def _rejection_error(response: Any, api_key: str) -> ClipCloudError:
    """A refused request: nothing was generated or charged."""
    status_code = _status_code(response)
    detail = _response_error(response, api_key)
    lowered = detail.lower()
    if "not enough" in lowered or "balance" in lowered:
        return ClipCloudBalanceError(
            "ClipCloud: not enough balance; top up at "
            "https://clipcloud.cliplabs.top/panel/ or wait for tomorrow's free "
            f"images. HTTP {status_code}, {detail}"
        )
    if status_code in {401, 403}:
        return ClipCloudError(
            "ClipCloud rejected the API key; check the key (clipcloud_api_key "
            f"in config.toml). HTTP {status_code}, {detail}"
        )
    return ClipCloudError(f"ClipCloud image request rejected: HTTP {status_code}, {detail}")


def quote_price(style: str, settings: Mapping[str, Any] | None = None) -> dict[str, Any]:
    """Return the price of one image in USD and the free images left today.

    Both calls are free: ``check_cost`` returns the price without generating
    anything, and the balance call only reads the key's balance.
    """
    api_key = get_api_key(settings)
    if not api_key:
        raise ClipCloudError("ClipCloud image generation requires a ClipCloud API key")
    request_options = {
        "headers": _headers(api_key),
        "proxies": config.proxy,
        "verify": _tls_verify(),
        "timeout": QUOTE_TIMEOUT,
        "allow_redirects": False,
    }
    result: dict[str, Any] = {"style": style, "usd_per_image": None, "free_images_left": None}
    try:
        response = trace_http_call(
            "POST", requests.post,
            f"{BASE_URL}/api/creation",
            json={"prompt": "price check", "styleName": style, "count": 1, "check_cost": True},
            **request_options,
        )
        if not 200 <= _status_code(response) < 300:
            raise _rejection_error(response, api_key)
        result["usd_per_image"] = round(float(response.json()["cost"]) * CREDIT_USD, 6)
        response = trace_http_call(
            "GET", requests.get, f"{BASE_URL}/api/users/mybalance", **request_options
        )
        if 200 <= _status_code(response) < 300:
            free = (response.json() or {}).get("free_balance")
            if isinstance(free, (int, float)) and not isinstance(free, bool):
                result["free_images_left"] = int(free)
        return result
    except ClipCloudError:
        raise
    except Exception as exc:
        raise ClipCloudError(
            "ClipCloud price check failed: "
            f"error={type(exc).__name__}, detail={_redact_secret(exc, api_key)}"
        ) from exc


def generate_image(
    search_term: str,
    video_aspect: VideoAspect = VideoAspect.portrait,
) -> tuple[bytes | None, str]:
    """Generate one image for a script segment.

    Returns ``(image bytes, creation id)``, or ``(None, creation id)`` when the
    content filter blocked the image (not charged), so the caller moves on to
    the next segment.  Errors that would repeat for every segment, or that
    leave a billed generation in an unknown state, raise.
    """
    api_key = get_api_key()
    if not api_key:
        raise ClipCloudError("ClipCloud image generation requires a ClipCloud API key")
    term = str(search_term or "").strip()[:MAX_PROMPT_LENGTH]
    if not term:
        raise ClipCloudError("ClipCloud search term must not be empty")
    try:
        aspect = VideoAspect(video_aspect)
    except (TypeError, ValueError) as exc:
        raise ClipCloudError("ClipCloud video aspect is invalid") from exc
    style = style_for(aspect)
    payload: dict[str, Any] = {"prompt": term, "styleName": style, "count": 1}
    negative_prompt = _negative_prompt()
    if negative_prompt:
        payload["negative_prompt"] = negative_prompt
    headers = _headers(api_key)
    logger.info(f"generating image with ClipCloud: style={style}, term={term!r}")

    body = _submit(payload, headers, api_key)
    creation_id = str(body.get("creation_id") or "").strip()
    if not creation_id:
        raise ClipCloudUnconfirmedTaskError(
            "ClipCloud accepted the request without returning a creation_id"
        )
    logger.info(f"ClipCloud generation created: id={creation_id}")

    result = _wait_for_creation(creation_id, headers, api_key)
    if result is None:
        return None, creation_id
    urls = [
        url for url in result.get("results") or []
        if isinstance(url, str) and url.startswith(("http://", "https://"))
    ]
    if not urls:
        raise ClipCloudError(
            f"ClipCloud generation finished without an image: id={creation_id}",
            task_id=creation_id,
        )
    censored = result.get("censored") or 0
    if censored:
        logger.warning(f"ClipCloud content filter blocked {censored} image(s): id={creation_id}")
    # Result links are temporary, so download at once.  They need no key.
    return _download_image(urls[0], creation_id), creation_id


def _submit(payload: dict[str, Any], headers: dict[str, str], api_key: str) -> dict[str, Any]:
    """POST once per attempt, waiting out ``429`` answers; return the JSON body.

    A ``429`` means the request was not accepted, so sending it again is safe.
    Any answer that may hide an accepted generation raises
    :class:`ClipCloudUnconfirmedTaskError` and is never sent again.
    """
    busy_attempts = 0
    while True:
        generation_progress.submitting("clipcloud_image")
        try:
            response = trace_http_call(
                "POST", requests.post,
                f"{BASE_URL}/api/creation",
                json=payload,
                headers=headers,
                proxies=config.proxy,
                verify=_tls_verify(),
                timeout=SUBMIT_TIMEOUT,
                allow_redirects=False,
            )
        except Exception as exc:
            raise ClipCloudUnconfirmedTaskError(
                "ClipCloud submission returned no response; a paid generation "
                "may already exist: "
                f"error={type(exc).__name__}, detail={_redact_secret(exc, api_key)}"
            ) from exc

        status_code = _status_code(response)
        if status_code == 429:
            busy_attempts += 1
            delay = _retry_after_seconds(response, DEFAULT_BUSY_RETRY_SECONDS)
            if busy_attempts > MAX_SUBMIT_BUSY_RETRIES or delay > MAX_BUSY_RETRY_SECONDS:
                raise ClipCloudError(
                    "ClipCloud is busy; no generation was started: "
                    f"HTTP 429, {_response_error(response, api_key)}"
                )
            logger.warning(
                "ClipCloud is busy; submitting again after a pause: "
                f"attempt={busy_attempts}/{MAX_SUBMIT_BUSY_RETRIES}, retry_in={delay:.0f}s"
            )
            time.sleep(delay)
            continue
        if 300 <= status_code < 400:
            location = getattr(response, "headers", {}).get("Location", "")
            raise ClipCloudUnconfirmedTaskError(
                "ClipCloud submission returned an unexpected redirect; the "
                "generation state is unknown: "
                f"HTTP {status_code}, location={_redact_secret(location, api_key)}"
            )
        if status_code == 408 or status_code >= 500:
            raise ClipCloudUnconfirmedTaskError(
                f"ClipCloud submission failed with HTTP {status_code}; a paid "
                "generation may already exist. Check your balance at "
                "https://clipcloud.cliplabs.top/panel/ before trying again"
            )
        if not 200 <= status_code < 300:
            raise _rejection_error(response, api_key)
        try:
            body = response.json()
        except Exception as exc:
            raise ClipCloudUnconfirmedTaskError(
                "ClipCloud submission returned an unreadable response; a paid "
                f"generation may already exist: error={type(exc).__name__}"
            ) from exc
        if not isinstance(body, dict):
            raise ClipCloudUnconfirmedTaskError(
                "ClipCloud submission returned a malformed response"
            )
        if body.get("success") is False:
            # An explicit refusal: nothing was generated or charged.
            raise _rejection_error(response, api_key)
        return body


def _wait_for_creation(
    creation_id: str, headers: dict[str, str], api_key: str
) -> dict[str, Any] | None:
    """Poll a generation; ``None`` means the filter blocked it (not charged)."""
    deadline = time.monotonic() + _bounded_float(
        "clipcloud_run_timeout", DEFAULT_RUN_TIMEOUT_SECONDS, 60.0, 7200.0
    )
    poll_interval = _bounded_float(
        "clipcloud_poll_interval", DEFAULT_POLL_INTERVAL_SECONDS, 1.0, 60.0
    )
    status_url = f"{BASE_URL}/api/creation/{quote(creation_id, safe='')}"
    generation_progress.remote("clipcloud_image", creation_id)
    consecutive_failures = 0

    def still_running(cause: Exception | None = None):
        error = ClipCloudUnconfirmedTaskError(
            "ClipCloud image is still not ready after the configured local wait "
            f"timeout (clipcloud_run_timeout): id={creation_id}. It may still "
            "finish and be charged; nothing was sent again.",
            task_id=creation_id,
        )
        if cause is not None:
            raise error from cause
        raise error

    while True:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            still_running()
        # Images take minutes; wait before each check instead of after it.
        time.sleep(min(poll_interval, remaining))
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            still_running()

        phase_timeout = max(min(remaining / 2.0, 30.0), 0.001)
        try:
            response = trace_http_call(
                "GET", requests.get,
                status_url,
                headers=headers,
                proxies=config.proxy,
                verify=_tls_verify(),
                timeout=(phase_timeout, phase_timeout),
                allow_redirects=False,
            )
            status_code = _status_code(response)
            if 300 <= status_code < 400:
                raise ClipCloudUnconfirmedTaskError(
                    "ClipCloud status check returned an unexpected redirect: "
                    f"HTTP {status_code}, id={creation_id}",
                    task_id=creation_id,
                )
            if status_code in RETRYABLE_STATUS_CODES:
                raise requests.exceptions.HTTPError(f"HTTP {status_code}", response=response)
            if not 200 <= status_code < 300:
                raise ClipCloudUnconfirmedTaskError(
                    "ClipCloud generation status is unknown: "
                    f"HTTP {status_code}, detail={_response_error(response, api_key)}, "
                    f"id={creation_id}",
                    task_id=creation_id,
                )
            body = response.json()
            if not isinstance(body, dict):
                raise ClipCloudUnconfirmedTaskError(
                    f"ClipCloud status response is malformed: id={creation_id}",
                    task_id=creation_id,
                )
            returned_id = str(body.get("creation_id") or "").strip()
            if returned_id and returned_id != creation_id:
                raise ClipCloudUnconfirmedTaskError(
                    "ClipCloud status response belongs to another generation: "
                    f"id={creation_id}, returned_id={returned_id}",
                    task_id=creation_id,
                )
        except ClipCloudUnconfirmedTaskError:
            raise
        except Exception as exc:
            if not _is_retryable_error(exc):
                raise ClipCloudUnconfirmedTaskError(
                    "ClipCloud status check failed and the generation state is "
                    f"unknown: error={type(exc).__name__}, id={creation_id}",
                    task_id=creation_id,
                ) from exc
            consecutive_failures += 1
            generation_progress.remote("clipcloud_image", creation_id, retrying=True)
            if consecutive_failures > MAX_POLL_RETRIES:
                raise ClipCloudUnconfirmedTaskError(
                    "ClipCloud status checks failed after retries; the paid "
                    f"generation may still finish remotely: id={creation_id}",
                    task_id=creation_id,
                ) from exc
            logger.warning(
                "ClipCloud status check hit a transient error; checking the same "
                f"generation again: id={creation_id}, "
                f"attempt={consecutive_failures}/{MAX_POLL_RETRIES}"
            )
            continue

        consecutive_failures = 0
        status = str(body.get("status") or "").strip().lower()
        results = body.get("results")
        if isinstance(results, list) and results:
            generation_progress.remote("clipcloud_image", creation_id, "succeeded")
            return body
        if body.get("success") is False or (isinstance(results, list) and not status):
            # Every image was blocked by the content filter; nothing is
            # charged.  Skip this segment.
            generation_progress.remote("clipcloud_image", creation_id, "failed")
            logger.error(
                "ClipCloud made no image for this segment: "
                f"id={creation_id}, censored={body.get('censored') or 0}, "
                f"detail={_redact_secret(body.get('message'), api_key)}"
            )
            return None
        if status not in ACTIVE_STATUSES:
            raise ClipCloudUnconfirmedTaskError(
                f"ClipCloud returned an unknown status: id={creation_id}, status={status!r}",
                task_id=creation_id,
            )
        generation_progress.remote("clipcloud_image", creation_id, status or "in_progress")


def _download_image(image_url: str, creation_id: str) -> bytes:
    """Download a generated image, retrying the same link."""
    failure = "no download attempt was made"
    for attempt in range(1, IMAGE_DOWNLOAD_ATTEMPTS + 1):
        response = None
        try:
            # The result link needs no credentials; never send the API key.
            response = trace_http_call(
                "GET", requests.get,
                image_url,
                headers={"User-Agent": USER_AGENT},
                proxies=config.proxy,
                verify=_tls_verify(),
                timeout=(30, 120),
                stream=True,
            )
            status_code = _status_code(response)
            if status_code == 200:
                content = bytearray()
                for chunk in response.iter_content(chunk_size=64 * 1024):
                    if not chunk:
                        continue
                    if len(content) + len(chunk) > MAX_IMAGE_BYTES:
                        raise ClipCloudError(
                            f"ClipCloud image exceeds {MAX_IMAGE_BYTES} bytes: id={creation_id}",
                            task_id=creation_id,
                        )
                    content.extend(chunk)
                if content:
                    return bytes(content)
                failure = "empty download"
            else:
                failure = f"HTTP {status_code}"
        except ClipCloudError:
            raise
        except Exception as exc:
            failure = f"error={type(exc).__name__}"
        finally:
            if response is not None:
                try:
                    response.close()
                except Exception:
                    pass
        if attempt < IMAGE_DOWNLOAD_ATTEMPTS:
            logger.warning(
                "ClipCloud image download failed, retrying the same link: "
                f"id={creation_id}, attempt={attempt}/{IMAGE_DOWNLOAD_ATTEMPTS}, {failure}"
            )
            time.sleep(RETRY_BASE_SECONDS * attempt)
    raise ClipCloudError(
        f"ClipCloud image could not be downloaded: id={creation_id}, {failure}",
        task_id=creation_id,
    )
