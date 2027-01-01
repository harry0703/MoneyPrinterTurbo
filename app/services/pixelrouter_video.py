"""Pixel Router text-to-video material with one submission per clip."""

import hashlib
import json
import math
import os
import re
import time
import uuid
from dataclasses import dataclass, field
from http.client import HTTPSConnection, HTTPException
from urllib.parse import urljoin, urlsplit

import requests

from app.config import config
from app.models.schema import MaterialInfo, VideoAspect
from app.services import generation_progress
from app.services.video_task_download import download_content

PROVIDER = "pixelrouter"
ORIGIN = "https://pixelrouter.ai"
API_KEY_URL = ORIGIN + "/dashboard?tab=keys"
DOCS_URL = ORIGIN + "/docs"
MODELS_URL = ORIGIN + "/models"
DEFAULT_MODEL = "auto"
MAX_PROMPT_LENGTH = 2000
MAX_USD = 2


@dataclass(frozen=True)
class VideoModel:
    label: str
    seconds: int
    resolution: str


MODELS = {
    DEFAULT_MODEL: VideoModel("Auto", 5, "Auto"),
    "bytedance/seedance-2-5": VideoModel("Seedance 2.5", 5, "Auto"),
}


class PixelRouterVideoError(RuntimeError):
    def __init__(self, message: str, task_id: str = ""):
        super().__init__(message)
        self.task_id = task_id


class ResponseUnavailable(RuntimeError):
    """A temporary error. A status check may be repeated after it, the paid POST never."""


@dataclass(frozen=True)
class VideoSettings:
    key: str = field(repr=False)
    model: str

    def charge_signature(self) -> str:
        # 确认绑定 Key 与模型，避免排队后使用已被其他会话修改的付费配置。
        return hashlib.sha256(f"{self.key}\0{self.model}".encode()).hexdigest()


def get_api_key(settings=None) -> str:
    values = config.app if settings is None else settings
    return (
        str(values.get("pixelrouter_api_key") or "").strip() or os.getenv("PIXELROUTER_API_KEY", "").strip()
    )


def configured_model(settings) -> str:
    return str(settings.get("pixelrouter_video_model") or "").strip() or DEFAULT_MODEL


def video_settings(settings=None):
    values = config.app if settings is None else settings
    key = get_api_key(values)
    if not re.fullmatch(r"pr_(?:test_[a-f0-9]{48}|live_[a-f0-9]{64})", key):
        raise PixelRouterVideoError("Pixel Router video generation requires an API key")
    model = configured_model(values)
    if model not in MODELS:
        raise PixelRouterVideoError("Unsupported Pixel Router text-to-video model")
    return VideoSettings(key, model)


def prepare_prompt(search_term) -> str:
    prompt = str(search_term or "").strip()
    if not prompt or len(prompt) > MAX_PROMPT_LENGTH:
        raise PixelRouterVideoError(
            f"Pixel Router video prompt must contain 1–{MAX_PROMPT_LENGTH} characters"
        )
    return prompt


def request(key, path, payload=None, token=None):
    conn = HTTPSConnection("pixelrouter.ai", timeout=45)
    headers = {"Authorization": "Bearer " + key, "Content-Type": "application/json"}
    if token:
        headers["Idempotency-Key"] = token
    try:
        conn.request(
            "POST" if payload else "GET", "/v1/" + path, json.dumps(payload) if payload else None, headers
        )
        response = conn.getresponse()
        if not 200 <= response.status < 300:
            temporary = response.status in {408, 429} or response.status >= 500
            raise (ResponseUnavailable if temporary else RuntimeError)(
                f"Pixel Router HTTP {response.status}. Check settings, budget and activity."
            )
        data = json.loads(response.read(262145))
        if not isinstance(data, dict) or data.get("sandbox") is not key.startswith("pr_test_"):
            raise ValueError
        return data
    except (ValueError, OSError, HTTPException):
        raise ResponseUnavailable("Pixel Router response unavailable. Check activity before retrying.") from None
    finally:
        conn.close()


def amount(value):
    if type(value) not in (int, float) or not math.isfinite(value) or value < 0:
        raise ValueError("Invalid USD amount")
    return value


def generate(prompt, ratio, model, *, key, limit, seconds, pause=time.sleep, token=None, on_receipt=None):
    kind = "video"
    key = key.strip()
    if not re.fullmatch(r"pr_(?:test_[a-f0-9]{48}|live_[a-f0-9]{64})", key):
        raise ValueError("Set a valid Pixel Router API key")
    if not prompt.strip():
        raise ValueError("Choose image or video and supply a text prompt")
    sandbox = key.startswith("pr_test_")
    if not amount(limit):
        raise ValueError("Set a positive per-output spending limit")
    body = dict(type=kind, prompt=prompt, aspect_ratio=ratio, model=model, max_cost=limit)
    if not sandbox:
        body["duration"] = seconds

    def verify(row):
        name = row.get("model")
        cost = amount(row.get("cost_usd"))
        if (
            row.get("type") != kind
            or not isinstance(name, str)
            or not re.fullmatch(r"[\w.-]+/[\w.-]+", name)
            or body["model"] not in ("auto", name)
            or cost > body["max_cost"]
        ):
            raise ValueError("Unexpected or over-budget Pixel Router response")
        return cost

    # Pin Auto's choice. The second quote cannot raise the first ceiling.
    for _ in range(2 if model == "auto" else 1):
        quote = request(key, "quotes", body)
        cost = verify(quote)
        body.update(model=quote["model"], max_cost=cost or min(0.000001, body["max_cost"]))
    wallet = request(key, "balance")
    remaining = wallet.get("key_remaining_usd")
    if (
        wallet.get("frozen") is not False
        or amount(wallet.get("available_usd")) < cost
        or (remaining is not None and amount(remaining) < cost)
    ):
        raise ValueError("Check Pixel Router balance and API key limit")

    # Never repeat the generation POST after a lost response.
    job = request(key, "generations", body, token or str(uuid.uuid4()))
    receipt = job.get("id")
    prefix = "gen_" if sandbox else "live_"
    if not isinstance(receipt, str) or not re.fullmatch(
        prefix + r"[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}", receipt
    ):
        raise ValueError("Invalid Pixel Router receipt. Check activity before retrying.")
    if on_receipt:
        on_receipt(receipt)
    deadline = time.monotonic() + 900
    failures = 0
    while True:
        cost = verify(job)
        if job.get("id") != receipt:
            raise ValueError("Pixel Router receipt changed")
        if job.get("status") == "completed":
            break
        if job.get("status") not in ("pending", "unknown") or time.monotonic() >= deadline:
            raise RuntimeError(f"Check Pixel Router activity for {receipt} before retrying")
        pause(5)
        try:
            job = request(key, "generations/" + receipt)
            failures = 0
        except ResponseUnavailable:
            # The clip is still rendering, and paid for, while its status cannot be read.
            failures += 1
            if failures > 5:
                raise
    url = job.get("output")
    if sandbox and isinstance(url, str) and url.startswith("/media/"):
        url = urljoin(ORIGIN, url)
    parsed = urlsplit(url or "")
    if (
        parsed.scheme != "https"
        or not parsed.hostname
        or parsed.username is not None
        or parsed.port not in (None, 443)
        or (sandbox and (parsed.netloc != "pixelrouter.ai" or not parsed.path.startswith("/media/")))
    ):
        raise ValueError("Invalid Pixel Router output URL")
    return {
        "url": url,
        "model": job["model"],
        "id": receipt,
        "sandbox": sandbox,
        "cost_usd": 0 if sandbox else cost,
    }


def _download_request(method, url, **kwargs):
    parts = urlsplit(url)
    if (
        parts.scheme != "https"
        or not parts.hostname
        or parts.username is not None
        or parts.port not in (None, 443)
    ):
        raise ValueError("Expected HTTPS media")
    with requests.Session() as session:
        session.trust_env = False
        return session.request(method, url, allow_redirects=False, **kwargs)


def generate_video(*, search_term, video_aspect, output_dir, settings: VideoSettings) -> MaterialInfo:
    prompt = prepare_prompt(search_term)
    try:
        aspect = VideoAspect(video_aspect)
    except ValueError:
        raise PixelRouterVideoError("Expected 16:9, 9:16 or 1:1") from None
    job_id = ""

    def submitted(receipt):
        nonlocal job_id
        job_id = receipt
        generation_progress.remote(PROVIDER, receipt, "pending")

    generation_progress.submitting(PROVIDER)
    try:
        result = generate(
            prompt,
            aspect.value,
            settings.model,
            key=settings.key,
            limit=MAX_USD,
            seconds=MODELS[settings.model].seconds,
            on_receipt=submitted,
        )
        path, duration, width, height = download_content(
            _download_request,
            provider=PROVIDER,
            task_id=job_id,
            url=result["url"],
            headers={},
            output_dir=output_dir,
        )
    except Exception as exc:
        raise PixelRouterVideoError(
            f"Pixel Router failed ({type(exc).__name__}). Check activity before retrying.", job_id
        ) from None
    return MaterialInfo(
        provider=PROVIDER,
        url=str(path),
        duration=duration,
        source_info={
            "provider": PROVIDER,
            "asset_id": job_id,
            "search_term": prompt,
            "rendition": {"id": result["model"], "width": width, "height": height},
        },
    )
