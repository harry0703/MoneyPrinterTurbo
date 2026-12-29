"""Generate text-to-video materials through the Flatkey video API."""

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

PROVIDER = "flatkey"
# Not configurable, so the API key is only ever sent to this host.
VIDEOS_URL = "https://router.flatkey.ai/v1/videos"
API_KEY_URL = "https://console.flatkey.ai/sign-up?redirect=/keys&utm_source=moneyprinterturbo"
DOCS_URL = "https://docs.flatkey.ai/guides/video-generation"
MODELS_URL = "https://flatkey.ai/models?utm_source=moneyprinterturbo"
# Lists every ordered clip with its result.
HISTORY_URL = "https://console.flatkey.ai/usage-logs/task"
DEFAULT_MODEL = "seedance-2.0-mini"
# Every model below accepts at least this many characters.
MAX_PROMPT_LENGTH = 2_000
SUBMIT_ATTEMPTS = 3
BUSY_SECONDS = 10
# The interval Flatkey's guide asks for.
POLL_SECONDS = 15
MAX_WAIT_SECONDS = 3600
# Flatkey hands out ten finished clips a minute to one address.
DOWNLOAD_ATTEMPTS = 4
DOWNLOAD_LIMIT_SECONDS = 20


@dataclass(frozen=True)
class VideoModel:
    label: str
    seconds: int
    resolution: str
    # Whether the model is asked for a clip without sound. The sound of a clip is never used.
    silent: bool = True


# Models that start from text alone and render 16:9, 9:16 and 1:1, each at its lowest resolution.
MODELS = {
    DEFAULT_MODEL: VideoModel("Seedance 2.0 Mini", 5, "480p"),
    "seedance-2.0-fast": VideoModel("Seedance 2.0 Fast", 5, "480p"),
    "seedance-2.0": VideoModel("Seedance 2.0", 5, "480p"),
    "seedance-2.5-flash": VideoModel("Seedance 2.5 Flash", 5, "480p"),
    "seedance-2.5": VideoModel("Seedance 2.5", 5, "480p"),
    "happywan": VideoModel("HappyWan", 5, "480p"),
    "wan3.0-video": VideoModel("Wan 3.0", 5, "480p"),
    "MiniMax-H3": VideoModel("MiniMax H3", 5, "768P", silent=False),
    "magi-2": VideoModel("MAGI-2", 5, "1080p", silent=False),
}


class FlatkeyVideoError(RuntimeError):
    def __init__(self, message: str, task_id: str = ""):
        super().__init__(message)
        self.task_id = task_id


@dataclass(frozen=True)
class VideoSettings:
    key: str = field(repr=False)
    model: str


def get_api_key(settings=None) -> str:
    """The key of the video source, else the environment's, else the key of the script models."""
    values = config.app if settings is None else settings
    return (
        str(values.get("flatkey_video_api_key") or "").strip()
        or os.getenv("FLATKEY_API_KEY", "").strip()
        or str(values.get("flatkey_api_key") or "").strip()
    )


def configured_model(settings) -> str:
    return str(settings.get("flatkey_video_model") or "").strip() or DEFAULT_MODEL


def video_settings(settings=None) -> VideoSettings:
    values = config.app if settings is None else settings
    key = get_api_key(values)
    if not key:
        raise FlatkeyVideoError("Flatkey video generation requires an API key")
    model = configured_model(values)
    if model not in MODELS:
        raise FlatkeyVideoError("Unsupported Flatkey text-to-video model")
    return VideoSettings(key, model)


def build_payload(model: str, prompt: str, aspect: VideoAspect) -> dict:
    profile = MODELS[model]
    payload = {
        "model": model, "content": [{"type": "text", "text": prompt}],
        "resolution": profile.resolution, "ratio": aspect.value, "duration": profile.seconds,
    }
    if profile.silent:
        payload["generate_audio"] = False
    return payload


def prepare_prompt(search_term) -> str:
    prompt = str(search_term or "").strip()
    if not prompt or len(prompt) > MAX_PROMPT_LENGTH:
        raise FlatkeyVideoError(f"Flatkey video prompt must contain 1–{MAX_PROMPT_LENGTH} characters")
    return prompt


def _request(method, url, **kwargs):
    verify = config.app.get("tls_verify", True)
    if isinstance(verify, str):
        verify = verify.strip().lower() not in {"false", "0", "off", "no", ""}
    return trace_http_call(
        method, getattr(requests, method.lower()), url,
        proxies=config.proxy, verify=bool(verify), allow_redirects=False, **kwargs,
    )


def _headers(settings):
    # The title tells Flatkey which program a request comes from; it carries no user data.
    return {"Authorization": f"Bearer {settings.key}", "X-Title": "MoneyPrinterTurbo"}


def _send(method, url, settings, **kwargs):
    """Return the status and JSON object of an answer, or 0 when none arrived."""
    try:
        with _request(method, url, headers=_headers(settings), **kwargs) as response:
            try:
                body = response.json()
            except (ValueError, TypeError):
                body = None
            return response.status_code, body if isinstance(body, dict) else {}
    except requests.RequestException:
        return 0, {}


def _error(body):
    error = body.get("error")
    return error if isinstance(error, dict) else body


def _details(body, key):
    error = _error(body)
    message = " ".join(str(item) for item in (error.get("code"), error.get("message")) if item)
    # The WebUI renders errors as Markdown, where the words between two dollar signs become a formula.
    message = message.replace(key, "***").replace("$", "USD ")
    return str(sanitize_payload(message))[:500]


def _submit(payload, settings) -> str:
    logger.info(f"Flatkey video submission: model={settings.model}")
    for attempt in range(1, SUBMIT_ATTEMPTS + 1):
        status_code, body = _send("POST", VIDEOS_URL, settings, json=payload, timeout=(15, 180))
        # The API does not recognize a repeated order. A busy model has taken none, so
        # that is the only answer after which asking again cannot buy a second clip.
        if status_code != 429:
            break
        if attempt == SUBMIT_ATTEMPTS:
            raise FlatkeyVideoError("Flatkey video request refused: HTTP 429, the model is busy; try again later")
        generation_progress.remote(PROVIDER, "", retrying=True)
        time.sleep(BUSY_SECONDS * attempt)
    task_id = str(body.get("id") or "")
    if 200 <= status_code < 300 and re.fullmatch(r"[A-Za-z0-9_-]{1,128}", task_id):
        return task_id
    details = _details(body, settings.key)
    reason = f"HTTP {status_code or 'no response'} {details}".rstrip()
    # An error in the API's own format is final and costs nothing. A server error without a
    # code, a gateway's page and a lost connection leave open whether the clip was ordered.
    refused = bool(details) if status_code < 500 else bool(_error(body).get("code"))
    if status_code >= 400 and refused:
        raise FlatkeyVideoError(f"Flatkey video request refused: {reason}")
    raise FlatkeyVideoError(f"Flatkey submission unconfirmed: {reason}; look at {HISTORY_URL} before retrying")


def _wait(task_id, settings):
    deadline = time.monotonic() + MAX_WAIT_SECONDS
    previous_status = ""
    while time.monotonic() < deadline:
        time.sleep(POLL_SECONDS)
        status_code, body = _send("GET", f"{VIDEOS_URL}/{task_id}", settings, timeout=(15, 60))
        # The clip is still rendering, and paid for, while its status cannot be read.
        if status_code in {0, 408, 429} or status_code >= 500:
            generation_progress.remote(PROVIDER, task_id, retrying=True)
            continue
        details = _details(body, settings.key)
        if status_code != 200:
            raise FlatkeyVideoError(
                f"Flatkey video status unavailable: HTTP {status_code} {details}; "
                f"the clip may still finish, look at {HISTORY_URL}", task_id,
            )
        status = str(body.get("status") or "")
        generation_progress.remote(PROVIDER, task_id, status)
        if status != previous_status:
            logger.info(f"Flatkey video generation: id={task_id}, status={status}")
            previous_status = status
        if status == "completed":
            return
        if status == "failed":
            raise FlatkeyVideoError(f"Flatkey video generation failed and is refunded: {details}", task_id)
    raise FlatkeyVideoError(
        f"Flatkey video generation has no result after {MAX_WAIT_SECONDS // 60} minutes; "
        f"the clip may still finish, look at {HISTORY_URL}", task_id,
    )


def _download_request(method, url, **kwargs):
    parts = urlsplit(url)
    if parts.scheme != "https" or not parts.hostname or parts.username or parts.password:
        raise ValueError("Flatkey returned an invalid video URL")
    for attempt in range(1, DOWNLOAD_ATTEMPTS + 1):
        response = _request(method, url, **kwargs)
        if response.status_code != 429 or attempt == DOWNLOAD_ATTEMPTS:
            return response
        response.close()
        time.sleep(DOWNLOAD_LIMIT_SECONDS)


def generate_video(*, search_term, video_aspect, output_dir, settings: VideoSettings) -> MaterialInfo:
    prompt = prepare_prompt(search_term)
    try:
        aspect = VideoAspect(video_aspect)
    except ValueError:
        raise FlatkeyVideoError("Flatkey video requires an aspect ratio of 16:9, 9:16 or 1:1") from None
    generation_progress.submitting(PROVIDER)
    task_id = _submit(build_payload(settings.model, prompt, aspect), settings)
    generation_progress.remote(PROVIDER, task_id, "queued")
    _wait(task_id, settings)
    try:
        # The key goes to Flatkey's own address only, not to the storage link it forwards to.
        path, duration, width, height = download_content(
            _download_request, provider=PROVIDER, task_id=task_id,
            url=f"{VIDEOS_URL}/{task_id}/content", headers=_headers(settings), output_dir=output_dir,
        )
    except Exception as exc:
        raise FlatkeyVideoError(
            f"Flatkey video download or validation failed ({type(exc).__name__}); the clip can still be "
            f"downloaded at no cost from {HISTORY_URL}", task_id,
        ) from None
    return MaterialInfo(
        provider=PROVIDER, url=str(path), duration=duration,
        source_info={
            "provider": PROVIDER, "search_term": prompt, "asset_id": task_id,
            "rendition": {"id": settings.model, "width": width, "height": height},
        },
    )
