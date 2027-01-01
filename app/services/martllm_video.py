"""MartLLM text-to-video material with one submission per clip.

API guide: https://martllm.com/docs/media
"""

import hashlib
import math
import os
import re
import time
import uuid
from dataclasses import dataclass, field

import requests

from app import __version__
from app.config import config
from app.models.schema import MaterialInfo, VideoAspect
from app.services import generation_progress
from app.services.video_task_download import download_content

PROVIDER = "martllm"
API_BASE = "https://api.martllm.com/v1"
API_KEY_URL = "https://martllm.com/signup?ref=agent:moneyprinterturbo&next=/dashboard/keys"
DOCS_URL = "https://martllm.com/docs/media"
MODELS_URL = "https://martllm.com/models?type=video"
DEFAULT_MODEL = "best-price:text-to-video"
DEFAULT_MAX_USD = 1.0
MAX_PROMPT_LENGTH = 2000
POLL_SECONDS = 5
RUN_TIMEOUT = 900
RESPONSE_LIMIT = 262144
USER_AGENT = f"MoneyPrinterTurbo/{__version__}"
_KEY = re.compile(r"(?:mart|ull)_[A-Za-z0-9_-]+")
_JOB_ID = re.compile(r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}")
_ERROR_CODE = re.compile(r"[a-z][a-z0-9_]{0,63}")
_ACTIVE_STATUSES = {"queued", "submitting", "running"}
_FAILED_STATUSES = {"failed", "canceled", "expired"}


@dataclass(frozen=True)
class VideoModel:
    label: str
    seconds: int
    resolution: str


# 只列出接受纯文本、5 秒且支持 16:9、9:16 和 1:1 的模型。
MODELS = {
    DEFAULT_MODEL: VideoModel("Best price (auto)", 5, "720p"),
    "pixverse/pixverse-v6": VideoModel("PixVerse V6", 5, "720p"),
    "alibaba/happy-wan/text-to-video": VideoModel("HappyWan", 5, "720p"),
}


class MartLLMVideoError(RuntimeError):
    def __init__(self, message: str, task_id: str = ""):
        super().__init__(message)
        self.task_id = task_id


class ResponseUnavailable(RuntimeError):
    """A temporary error. A status check may be repeated after it, the paid POST never."""


@dataclass(frozen=True)
class VideoSettings:
    key: str = field(repr=False)
    model: str
    max_usd: float

    def charge_signature(self) -> str:
        # 确认绑定 Key、模型与单段上限，避免排队后使用已被其他会话修改的付费配置。
        return hashlib.sha256(f"{self.key}\0{self.model}\0{self.max_usd!r}".encode()).hexdigest()


def get_api_key(settings=None) -> str:
    values = config.app if settings is None else settings
    return str(values.get("martllm_api_key") or "").strip() or os.getenv("MARTLLM_API_KEY", "").strip()


def configured_model(settings) -> str:
    return str(settings.get("martllm_video_model") or "").strip() or DEFAULT_MODEL


def configured_max_usd(settings) -> float:
    value = settings.get("martllm_video_max_usd")
    if value in (None, ""):
        return DEFAULT_MAX_USD
    if isinstance(value, bool):
        raise MartLLMVideoError("MartLLM per-clip limit must be a positive number of USD")
    try:
        limit = float(value)
    except (TypeError, ValueError):
        raise MartLLMVideoError("MartLLM per-clip limit must be a positive number of USD") from None
    if not math.isfinite(limit) or limit <= 0:
        raise MartLLMVideoError("MartLLM per-clip limit must be a positive number of USD")
    return limit


def video_settings(settings=None):
    values = config.app if settings is None else settings
    key = get_api_key(values)
    if not _KEY.fullmatch(key):
        raise MartLLMVideoError("MartLLM video generation requires an API key")
    model = configured_model(values)
    if model not in MODELS:
        raise MartLLMVideoError("Unsupported MartLLM text-to-video model")
    return VideoSettings(key, model, configured_max_usd(values))


def prepare_prompt(search_term) -> str:
    prompt = str(search_term or "").strip()
    if not prompt or len(prompt) > MAX_PROMPT_LENGTH:
        raise MartLLMVideoError(f"MartLLM video prompt must contain 1–{MAX_PROMPT_LENGTH} characters")
    return prompt


def _error_code(response) -> str:
    try:
        error = response.json().get("error")
        code = error.get("code") if isinstance(error, dict) else None
    except (ValueError, AttributeError):
        return ""
    return code if isinstance(code, str) and _ERROR_CODE.fullmatch(code) else ""


def request(key, path, payload=None, token=None):
    """One call to the MartLLM API. Errors carry the HTTP status and error code only."""
    headers = {"Authorization": "Bearer " + key, "User-Agent": USER_AGENT}
    if payload is not None:
        headers["Content-Type"] = "application/json"
    if token:
        headers["Idempotency-Key"] = token
    try:
        with requests.Session() as session:
            session.trust_env = False
            response = session.request(
                "POST" if payload is not None else "GET",
                f"{API_BASE}/{path}",
                json=payload,
                headers=headers,
                timeout=(15, 45),
                allow_redirects=False,
            )
            with response:
                if not 200 <= response.status_code < 300:
                    code = _error_code(response)
                    temporary = response.status_code in {408, 429} or response.status_code >= 500
                    raise (ResponseUnavailable if temporary else RuntimeError)(
                        f"MartLLM HTTP {response.status_code}{' ' + code if code else ''}. "
                        "Check settings, balance and Activity."
                    )
                if len(response.content) > RESPONSE_LIMIT:
                    raise ValueError
                data = response.json()
        if not isinstance(data, dict):
            raise ValueError
        return data
    except (ValueError, requests.RequestException):
        raise ResponseUnavailable("MartLLM response unavailable. Check Activity before retrying.") from None


def amount(value):
    if type(value) not in (int, float) or not math.isfinite(value) or value < 0:
        raise ValueError("Invalid USD amount")
    return value


def artifact_url(job_id: str) -> str:
    # 结果文件由 API 同源直接返回；Key 只发给这个地址。
    return f"{API_BASE}/media/artifacts/{job_id}/0"


def generate(prompt, ratio, model, *, key, limit, seconds, resolution, pause=None, token=None, on_receipt=None):
    pause = pause or time.sleep
    key = key.strip()
    if not _KEY.fullmatch(key):
        raise ValueError("Set a valid MartLLM API key")
    if not prompt.strip():
        raise ValueError("Supply a text prompt")
    if not amount(limit):
        raise ValueError("Set a positive per-clip spending limit")
    body = dict(
        model=model, prompt=prompt, aspect_ratio=ratio, duration_seconds=seconds,
        resolution=resolution, max_cost=limit,
    )

    # Free price check. Pin the model it resolved, so "best price" cannot change after the check.
    quote = request(key, "video/generations", dict(body, validate=True))
    name = quote.get("model")
    cost = max(amount(quote.get("cost_usd")), amount(quote.get("max_cost_usd")))
    if (
        quote.get("valid") is not True
        or not isinstance(name, str)
        or not re.fullmatch(r"[\w.-]+(?:/[\w.-]+)+", name)
        or (model != DEFAULT_MODEL and name != model)
    ):
        raise ValueError("Unexpected MartLLM quote")
    if cost > limit:
        raise ValueError("MartLLM quote is above the per-clip limit")
    body["model"] = name
    wallet = request(key, "balance")
    if amount(wallet.get("available_usd")) < cost:
        raise ValueError("Check MartLLM balance")

    # Never repeat the generation POST after a lost response. max_cost stays the
    # confirmed limit: no clip is billed above it.
    job = request(key, "video/generations", body, token or str(uuid.uuid4()))
    receipt = job.get("id")
    if not isinstance(receipt, str) or not _JOB_ID.fullmatch(receipt):
        raise ValueError("Invalid MartLLM job id. Check Activity before retrying.")
    if on_receipt:
        on_receipt(receipt)
    deadline = time.monotonic() + RUN_TIMEOUT
    failures = 0
    while True:
        if job.get("id") != receipt:
            raise ValueError("MartLLM job id changed")
        status = job.get("status")
        if status == "succeeded":
            break
        if status in _FAILED_STATUSES:
            raise RuntimeError(f"MartLLM job {receipt} {status}; it was not billed")
        if status not in _ACTIVE_STATUSES or time.monotonic() >= deadline:
            raise RuntimeError(f"Check MartLLM Activity for {receipt} before retrying")
        pause(POLL_SECONDS)
        try:
            job = request(key, "video/generations/" + receipt)
            failures = 0
        except ResponseUnavailable:
            # The clip is still rendering, and paid for, while its status cannot be read.
            failures += 1
            if failures > 5:
                raise
    results = job.get("results")
    if not isinstance(results, list) or not results:
        raise ValueError("MartLLM job finished without a video")
    return {"url": artifact_url(receipt), "model": job.get("model") or name, "id": receipt}


def _download_request(method, url, **kwargs):
    with requests.Session() as session:
        session.trust_env = False
        return session.request(method, url, allow_redirects=False, **kwargs)


def generate_video(*, search_term, video_aspect, output_dir, settings: VideoSettings) -> MaterialInfo:
    prompt = prepare_prompt(search_term)
    try:
        aspect = VideoAspect(video_aspect)
    except ValueError:
        raise MartLLMVideoError("Expected 16:9, 9:16 or 1:1") from None
    profile = MODELS[settings.model]
    job_id = ""

    def submitted(receipt):
        nonlocal job_id
        job_id = receipt
        generation_progress.remote(PROVIDER, receipt, "queued")

    generation_progress.submitting(PROVIDER)
    try:
        result = generate(
            prompt,
            aspect.value,
            settings.model,
            key=settings.key,
            limit=settings.max_usd,
            seconds=profile.seconds,
            resolution=profile.resolution,
            on_receipt=submitted,
        )
        path, duration, width, height = download_content(
            _download_request,
            provider=PROVIDER,
            task_id=job_id,
            url=result["url"],
            headers={"Authorization": "Bearer " + settings.key, "User-Agent": USER_AGENT},
            output_dir=output_dir,
        )
    except Exception as exc:
        detail = str(exc) if isinstance(exc, (ValueError, RuntimeError)) else ""
        if settings.key in detail:
            detail = ""
        raise MartLLMVideoError(
            f"MartLLM failed ({detail or type(exc).__name__}). Check Activity before retrying.", job_id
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
