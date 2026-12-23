"""Jalapeno Cloud 视频配置；复用 Seedance 的异步任务与付费重试边界。"""

import math
import os
from collections.abc import Mapping
from urllib.parse import quote, urlencode, urlsplit

from app.config import config
from app.models.schema import VideoAspect
from app.services import volcengine_seedance as seedance


CAMPAIGN_URL = "https://www.jalapeno-cloud.ai/MoneyPrinterTurbo"
MODELS_URL = "https://www.jalapeno-cloud.ai/models"
DEFAULT_BASE_URL = "https://api.jalapeno-cloud.ai/v2"
DEFAULT_MODEL = "MiniMax-H3"
DEFAULT_RESOLUTION = "1080p"
TASKS_PATH = "/video_generation"
DEFAULT_TASKS_URL = DEFAULT_BASE_URL + TASKS_PATH
SEEDANCE_BASE_URL = "https://api.jalapeno-cloud.ai/api/v3"
SEEDANCE_MODEL = "Doubao-Seedance-2-5-260628"
SEEDANCE_PATH = "/contents/generations/tasks"

HAPPYWAN_MODEL = "HappyWan"
HAPPYWAN_BASE_URL = "https://api.jalapeno-cloud.ai/api/v1"
HAPPYWAN_PATH = "/services/aigc/video-generation/video-synthesis"

# 设置页、配置说明和提交请求共用同一组地址，首项是新用户的默认模型。
MODEL_URLS = {
    DEFAULT_MODEL: (DEFAULT_BASE_URL, TASKS_PATH),
    HAPPYWAN_MODEL: (HAPPYWAN_BASE_URL, HAPPYWAN_PATH),
    SEEDANCE_MODEL: (SEEDANCE_BASE_URL, SEEDANCE_PATH),
}

# 同协议错误保留远端任务 ID，由任务编排层按素材来源归属恢复信息。
JalapenoVideoError = seedance.VolcEngineSeedanceError


class _OutputEndpoint(seedance.SeedanceEndpoint):
    """MiniMax 和 HappyWan 的任务回执在 output 内。"""

    def submission_id(self, body: dict) -> str:
        output = body.get("output", body)
        value = output.get("task_id") if isinstance(output, dict) else None
        if type(value) not in (str, int):
            return ""
        return str(value).strip()

    def parse_task(self, body: dict, task_id: str) -> dict:
        output = body.get("output", body)
        task = output.get("task", output) if isinstance(output, dict) else None
        if not isinstance(task, dict):
            raise seedance.VolcEngineSeedanceUnconfirmedTaskError(
                "Jalapeno Cloud returned an invalid task", task_id=task_id
            )
        for record in (output, task):
            returned_id = record.get("task_id", record.get("id"))
            if returned_id is not None and str(returned_id) != task_id:
                raise seedance.VolcEngineSeedanceUnconfirmedTaskError(
                    "Jalapeno Cloud returned a different task", task_id=task_id
                )
        status = str(task.get("task_status") or task.get("status") or "").strip().lower()
        content = task.get("content")
        content = content if isinstance(content, dict) else {}
        url = content.get("url") or content.get("video_url") or task.get("video_url")
        return {"status": status, "content": {"video_url": url}, "error": task.get("error")}


class _MiniMaxEndpoint(_OutputEndpoint):
    """Jalapeno 的 H3 查询按模型和任务 ID 定位，不使用 Seedance 的路径参数。"""

    def prepare_submission(self, payload: dict, headers: dict) -> None:
        super().prepare_submission(payload, headers)
        payload.pop("watermark")
        payload["resolution"] = self.resolution.upper()

    def query_url(self, task_id: str) -> str:
        base = self.tasks_url.removesuffix(TASKS_PATH)
        query = urlencode({"task_id": task_id, "filter.model": self.model})
        return f"{base}/query{TASKS_PATH}?{query}"

    def parse_task(self, body: dict, task_id: str) -> dict:
        if "items" not in body:
            return super().parse_task(body, task_id)
        # H3 的查询即使指定了任务 ID 也会返回列表，不能直接使用首条结果。
        items = body["items"]
        if isinstance(items, list):
            for item in items:
                if isinstance(item, dict) and item.get("id") == task_id:
                    return super().parse_task(item, task_id)
        raise seedance.VolcEngineSeedanceUnconfirmedTaskError(
            "Jalapeno Cloud did not return the requested MiniMax task", task_id=task_id
        )


class _HappyWanEndpoint(_OutputEndpoint):
    """HappyWan 使用 DashScope 异步视频接口。"""

    def prepare_submission(self, payload: dict, headers: dict) -> None:
        headers["X-DashScope-Async"] = "enable"
        prompt = payload["content"][0]["text"]
        parameters = {
            "reference_task_type": "auto",
            "resolution": self.resolution.upper(),
            "ratio": payload["ratio"],
            "duration": payload["duration"],
            "audio": self.generate_audio,
        }
        payload.clear()
        payload.update(model="happywan", input={"prompt": prompt}, parameters=parameters)

    def query_url(self, task_id: str) -> str:
        base = self.tasks_url.removesuffix(HAPPYWAN_PATH)
        return f"{base}/tasks/{quote(task_id, safe='')}"


def _model_for_path(path: str) -> str | None:
    for model, (base, suffix) in MODEL_URLS.items():
        if path.endswith((urlsplit(base).path, suffix)):
            return model
    return None


def video_defaults(values: Mapping) -> tuple[str, str]:
    """旧配置可能只保存了模型或地址，补齐同一协议的另一项。"""
    model = str(values.get("jalapeno_video_model") or "")
    base = str(values.get("jalapeno_video_base_url") or "")
    if not model:
        model = _model_for_path(base.strip().rstrip("/")) or (
            SEEDANCE_MODEL if base else DEFAULT_MODEL
        )
    model = model.strip()
    if model.lower() == "happywand":
        model = HAPPYWAN_MODEL
    model = next((name for name in MODEL_URLS if name.lower() == model.lower()), model)
    if not base:
        # 内置模型直接展示完整提交地址，旧版自定义模型沿用 Seedance 前缀。
        base = "".join(MODEL_URLS[model]) if model in MODEL_URLS else SEEDANCE_BASE_URL
    return model, base.strip().rstrip("/")


def get_api_key(settings: Mapping | None = None) -> str:
    values = config.app if settings is None else settings
    return (
        str(values.get("jalapeno_video_api_key", "") or "").strip()
        or os.getenv("JALAPENO_VIDEO_API_KEY", "").strip()
        or str(values.get("jalapeno_api_key", "") or "").strip()
    )


def is_enabled(settings: Mapping | None = None) -> bool:
    return bool(get_api_key(settings))


def _bounded_seconds(values, suffix, default, minimum, maximum):
    try:
        value = float(values.get(f"jalapeno_video_{suffix}", default))
    except (TypeError, ValueError):
        return default
    return min(max(value, minimum), maximum) if math.isfinite(value) else default


def duration_bounds(model: str) -> tuple[int, int]:
    # 旧版 Seedance 也使用 /api/v3，按实际模型区分时长限制。
    return {
        DEFAULT_MODEL: (4, 15),
        HAPPYWAN_MODEL: (2, 45),
        SEEDANCE_MODEL: (4, 30),
    }.get(model, (2, 30))


def is_official_video_url(base: str) -> bool:
    """只允许自动替换已知官方地址。域名不区分大小写，路径必须完全匹配。"""
    try:
        parts = urlsplit(base.strip().rstrip("/"))
    except ValueError:
        return False
    url = parts._replace(netloc=parts.netloc.lower()).geturl()
    return any(url in (prefix, prefix + path) for prefix, path in MODEL_URLS.values())


def resolve_tasks_url(model: str, base: str) -> str:
    """设置页和提交前共用地址校验，无需读取密钥或发起请求。"""
    base = base.strip().rstrip("/")
    try:
        parts = urlsplit(base)
        # urlsplit 不会主动校验端口；这里读取一次，避免配音后才发现地址非法。
        parts.port
    except ValueError as exc:
        raise JalapenoVideoError("Jalapeno Cloud video Base URL is invalid") from exc
    if (
        parts.scheme not in {"http", "https"}
        or not parts.hostname
        or parts.username
        or parts.password
        or parts.query
        or parts.fragment
    ):
        raise JalapenoVideoError(
            "Jalapeno Cloud video Base URL must be an HTTP(S) URL without credentials or query parameters"
        )
    # 切换模型时不把付费请求发到另一种协议，也不自动重试其他地址。
    # 旧版允许手填其他 Seedance 型号，继续使用原有协议。
    protocol = model if model in MODEL_URLS else SEEDANCE_MODEL
    address_model = _model_for_path(parts.path)
    expected_base, path = MODEL_URLS[protocol]
    if address_model and address_model != protocol:
        raise JalapenoVideoError(
            f"Jalapeno Cloud: {protocol} requires the {urlsplit(expected_base).path} endpoint"
        )
    return base if parts.path.endswith(path) else base + path


def endpoint(settings: Mapping | None = None) -> seedance.SeedanceEndpoint:
    """一次性校验并解析提交参数，非法地址在配音和付费提交前报错。"""
    values = config.app if settings is None else settings
    key = get_api_key(values)
    if not key:
        raise JalapenoVideoError("Jalapeno Cloud video requires an API key")
    model, base = video_defaults(values)
    tasks_url = resolve_tasks_url(model, base)
    if not model or len(model) > 200:
        raise JalapenoVideoError(
            "Jalapeno Cloud video model must contain 1-200 characters"
        )
    resolution = (
        str(values.get("jalapeno_video_resolution", DEFAULT_RESOLUTION)).strip().lower()
    )
    if resolution not in seedance.SUPPORTED_RESOLUTIONS:
        raise JalapenoVideoError(
            "Jalapeno Cloud video resolution must be 480p, 720p or 1080p"
        )
    min_duration, max_duration = duration_bounds(model)
    endpoint_type = {
        DEFAULT_MODEL: _MiniMaxEndpoint,
        HAPPYWAN_MODEL: _HappyWanEndpoint,
    }.get(model, seedance.SeedanceEndpoint)
    return endpoint_type(
        provider_id="jalapeno",
        display_name="Jalapeno Cloud",
        api_key=key,
        tasks_url=tasks_url,
        model=model,
        resolution=resolution,
        min_duration=min_duration,
        max_duration=max_duration,
        retry_initial_404=model == SEEDANCE_MODEL,
        run_timeout=_bounded_seconds(values, "run_timeout", 1800, 60, 7200),
        poll_interval=_bounded_seconds(values, "poll_interval", 5, 0.5, 60),
    )


def generate_videos(
    search_term: str,
    minimum_duration: int,
    video_aspect: VideoAspect = VideoAspect.portrait,
    *,
    endpoint_snapshot: seedance.SeedanceEndpoint | None = None,
):
    return seedance.generate_videos(
        search_term,
        minimum_duration,
        video_aspect,
        endpoint=endpoint_snapshot if endpoint_snapshot is not None else endpoint(),
    )
