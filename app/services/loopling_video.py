"""Generate text-to-video materials through the loopling video API."""

import os
import re
import time
import uuid
from dataclasses import dataclass, field
from datetime import datetime
from urllib.parse import urlsplit

import requests
from loguru import logger

from app.config import config
from app.models.schema import MaterialInfo, VideoAspect
from app.services import generation_progress
from app.services.video_task_download import download_content
from app.utils.request_logging import sanitize_payload, trace_http_call

PROVIDER = "loopling"
# Not configurable, so the API key is only ever sent to this host.
GENERATIONS_URL = "https://loopling.ai/v1/video/generations"
API_KEY_URL = "https://loopling.ai/developers/keys"
DOCS_URL = "https://loopling.ai/developers/docs/create-video-generation"
MODELS_URL = "https://loopling.ai/developers"
DEFAULT_MODEL = "seedance-2.0-mini"
# Every model below accepts at least this many characters.
MAX_PROMPT_LENGTH = 10_000
SUBMIT_ATTEMPTS = 3
POLL_SECONDS = 5
DEADLINE_GRACE_SECONDS = 60
# Bounds the wait if the API names no deadline, or an absurd one. It is usually within an hour.
MAX_WAIT_SECONDS = 6 * 3600


@dataclass(frozen=True)
class VideoModel:
    label: str
    seconds: int
    resolution: str
    # Some models always render sound and refuse generate_audio=false.
    silent: bool = True


# Models of GET /v1/models that start from text alone and render 16:9, 9:16 and 1:1,
# each at its lowest resolution.
MODELS = {
    DEFAULT_MODEL: VideoModel("Seedance 2.0 Mini", 5, "480p"),
    "seedance-2.0-fast": VideoModel("Seedance 2.0 Fast", 5, "480p"),
    "seedance-2.0": VideoModel("Seedance 2.0", 5, "480p"),
    "seedance-2.5-flash": VideoModel("Seedance 2.5 Flash", 5, "480p"),
    "seedance-2.5": VideoModel("Seedance 2.5", 5, "480p"),
    "seedance-2.6-flash": VideoModel("Seedance 2.6 Flash", 5, "480p"),
    "seedance-2.6": VideoModel("Seedance 2.6", 5, "720p"),
    "kling-4.0": VideoModel("Kling 4.0", 5, "720p"),
    "kling-4.5": VideoModel("Kling 4.5", 5, "480p", silent=False),
    "pixverse-v7": VideoModel("PixVerse V7", 5, "480p"),
    "happywan": VideoModel("HappyWan", 5, "480p"),
    "muse-video-2": VideoModel("Muse Video 2", 5, "720p", silent=False),
    "magi-2": VideoModel("MAGI-2", 5, "1080p", silent=False),
    "magi-2.5": VideoModel("MAGI-2.5", 5, "1080p", silent=False),
}


class LooplingVideoError(RuntimeError):
    def __init__(self, message: str, task_id: str = ""):
        super().__init__(message)
        self.task_id = task_id


@dataclass(frozen=True)
class VideoSettings:
    key: str = field(repr=False)
    model: str


def get_api_key(settings=None) -> str:
    values = config.app if settings is None else settings
    return str(values.get("loopling_api_key") or "").strip() or os.getenv("LOOPLING_API_KEY", "").strip()


def configured_model(settings) -> str:
    return str(settings.get("loopling_video_model") or "").strip() or DEFAULT_MODEL


def video_settings(settings=None) -> VideoSettings:
    values = config.app if settings is None else settings
    key = get_api_key(values)
    if not key:
        raise LooplingVideoError("loopling video generation requires an API key")
    model = configured_model(values)
    if model not in MODELS:
        raise LooplingVideoError("Unsupported loopling text-to-video model")
    return VideoSettings(key, model)


def build_payload(model: str, prompt: str, aspect: VideoAspect) -> dict:
    profile = MODELS[model]
    payload = {
        "model": model, "prompt": prompt, "resolution": profile.resolution,
        "aspect_ratio": aspect.value, "duration": profile.seconds,
        # Tells loopling which integration a request comes from; carries no user data.
        "metadata": {"client": "MoneyPrinterTurbo"},
    }
    if profile.silent:
        payload["generate_audio"] = False
    return payload


def prepare_prompt(search_term) -> str:
    prompt = str(search_term or "").strip()
    if not prompt or len(prompt) > MAX_PROMPT_LENGTH:
        raise LooplingVideoError(f"loopling video prompt must contain 1–{MAX_PROMPT_LENGTH} characters")
    return prompt


def _request(method, url, **kwargs):
    verify = config.app.get("tls_verify", True)
    if isinstance(verify, str):
        verify = verify.strip().lower() not in {"false", "0", "off", "no", ""}
    return trace_http_call(
        method, getattr(requests, method.lower()), url,
        proxies=config.proxy, verify=bool(verify), allow_redirects=False, **kwargs,
    )


def _send(method, url, **kwargs):
    """Return the status and JSON object of an answer, or 0 when none arrived."""
    try:
        with _request(method, url, **kwargs) as response:
            try:
                body = response.json()
            except (ValueError, TypeError):
                body = None
            return response.status_code, body if isinstance(body, dict) else {}
    except requests.RequestException:
        return 0, {}


def _error(body):
    error = body.get("error")
    return error if isinstance(error, dict) else {}


def _details(body, key):
    message = " ".join(str(item) for item in (_error(body).get("code"), _error(body).get("message")) if item)
    # The WebUI renders errors as Markdown, where the words between two dollar signs become a formula.
    message = message.replace(key, "***").replace("$", "USD ")
    return str(sanitize_payload(message))[:500]


def _submit(payload, settings):
    # Repeating a submission with the same key and body returns the first generation.
    idempotency_key = f"mpt-{uuid.uuid4().hex}"
    headers = {"Authorization": f"Bearer {settings.key}", "Idempotency-Key": idempotency_key}
    logger.info(f"loopling video submission: model={settings.model}, idempotency_key={idempotency_key}")
    for attempt in range(1, SUBMIT_ATTEMPTS + 1):
        status_code, body = _send("POST", GENERATIONS_URL, json=payload, headers=headers, timeout=(15, 60))
        if status_code in {200, 202} and re.fullmatch(r"vgen_[A-Za-z0-9_-]{1,128}", str(body.get("id"))):
            return body
        # An error in the API's own format is a final refusal that costs nothing, except 409
        # and 500. Those two, a gateway's page and a lost connection leave the outcome open.
        error = _error(body)
        refused = bool(error.get("type") and error.get("message")) and status_code not in {409, 500}
        reason = f"HTTP {status_code or 'no response'} {_details(body, settings.key)}".rstrip()
        if refused and attempt == 1:
            raise LooplingVideoError(f"loopling video request refused: {reason}")
        # Refusing a repeat does not rule out that the first submission was accepted.
        if refused or attempt == SUBMIT_ATTEMPTS:
            raise LooplingVideoError(
                f"loopling submission unconfirmed: {reason}; check your usage on loopling.ai "
                f"before retrying (idempotency key {idempotency_key})"
            )
        generation_progress.remote(PROVIDER, "", retrying=True)
        time.sleep(attempt)


def _allowed_seconds(generation):
    """The API's own time limit, measured from creation so that a wrong local clock is harmless."""
    try:
        created, deadline = (
            datetime.fromisoformat(generation[name]) for name in ("created_at", "deadline_at")
        )
        seconds = (deadline - created).total_seconds() + DEADLINE_GRACE_SECONDS
    except (KeyError, TypeError, ValueError):
        return MAX_WAIT_SECONDS
    return min(max(seconds, DEADLINE_GRACE_SECONDS), MAX_WAIT_SECONDS)


def _wait(generation, settings):
    generation_id = generation["id"]
    started = time.monotonic()
    previous_status = ""
    while True:
        status = str(generation.get("status") or "")
        generation_progress.remote(PROVIDER, generation_id, status)
        if status != previous_status:
            logger.info(f"loopling video generation: id={generation_id}, status={status}")
            previous_status = status
        if status == "succeeded":
            return generation
        if status in {"failed", "cancelled"}:
            raise LooplingVideoError(
                f"loopling video generation {status}: {_details(generation, settings.key)}", generation_id,
            )
        # The deadline may move later while a clip renders, so it is read from every answer.
        deadline = started + _allowed_seconds(generation)
        estimate = generation.get("estimated_seconds")
        interval = max(POLL_SECONDS, estimate / 10 if isinstance(estimate, (int, float)) else 0)
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise LooplingVideoError(
                    "loopling video generation passed its deadline without a result", generation_id,
                )
            time.sleep(min(interval, remaining))
            status_code, body = _send(
                "GET", f"{GENERATIONS_URL}/{generation_id}",
                headers={"Authorization": f"Bearer {settings.key}"}, timeout=(30, 30),
            )
            if status_code == 200 and body.get("id") == generation_id:
                generation = body
                break
            # The clip is still rendering, and paid for, while its status cannot be read.
            if status_code not in {0, 200, 408, 429} and status_code < 500:
                raise LooplingVideoError(
                    f"loopling video status unavailable: HTTP {status_code} "
                    f"{_details(body, settings.key)}; the clip may still finish", generation_id,
                )
            generation_progress.remote(PROVIDER, generation_id, retrying=True)


def _download_request(method, url, **kwargs):
    # The result is a signed storage link: HTTPS only, and never with the API key.
    parts = urlsplit(url)
    if parts.scheme != "https" or not parts.hostname or parts.username or parts.password:
        raise ValueError("loopling returned an invalid video URL")
    return _request(method, url, **kwargs)


def generate_video(*, search_term, video_aspect, output_dir, settings: VideoSettings) -> MaterialInfo:
    prompt = prepare_prompt(search_term)
    try:
        aspect = VideoAspect(video_aspect)
    except ValueError:
        raise LooplingVideoError("loopling video requires an aspect ratio of 16:9, 9:16 or 1:1") from None
    generation_progress.submitting(PROVIDER)
    generation = _wait(_submit(build_payload(settings.model, prompt, aspect), settings), settings)
    generation_id = generation["id"]
    charged = generation.get("usd_payg_charged")
    if isinstance(charged, (int, float)):
        logger.info(f"loopling video charge: id={generation_id}, usd={charged}")
    video = generation.get("video")
    url = video.get("url") if isinstance(video, dict) else None
    try:
        if not isinstance(url, str):
            raise ValueError("loopling returned no video URL")
        path, duration, width, height = download_content(
            _download_request, provider=PROVIDER, task_id=generation_id,
            url=url, headers={}, output_dir=output_dir,
        )
    except Exception as exc:
        raise LooplingVideoError(
            f"loopling video download or validation failed ({type(exc).__name__}); the clip is kept and "
            f"can be downloaded again at no cost: {generation_id}", generation_id,
        ) from None
    return MaterialInfo(
        provider=PROVIDER, url=str(path), duration=duration,
        source_info={
            "provider": PROVIDER, "search_term": prompt, "asset_id": generation_id,
            "rendition": {"id": settings.model, "width": width, "height": height},
        },
    )
