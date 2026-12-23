import math
import os
import time
from dataclasses import dataclass, field
from typing import Any, Mapping
from urllib.parse import quote_plus

import requests
from loguru import logger

from app.utils.request_logging import trace_http_call

from app.config import config
from app.services import generation_progress
from app.models.schema import MaterialInfo, VideoAspect


DEFAULT_BASE_URL = "https://ark.cn-beijing.volces.com/api/v3"
DEFAULT_MODEL_ID = "doubao-seedance-1-0-pro-250528"
DEFAULT_RESOLUTION = "1080p"
DEFAULT_MIN_DURATION_SECONDS = 2
DEFAULT_MAX_DURATION_SECONDS = 12
DEFAULT_POLL_INTERVAL_SECONDS = 5.0
DEFAULT_RUN_TIMEOUT_SECONDS = 1800.0
MAX_POLL_RETRIES = 5
RETRY_BASE_SECONDS = 1.0
MAX_ERROR_TEXT_LENGTH = 500
RETRYABLE_STATUS_CODES = frozenset({429, 500, 502, 503, 504})
TERMINAL_FAILURE_STATUSES = frozenset(
    {"failed", "cancelled", "canceled", "expired"}
)
# Ark itself reports "queued" before "running". Ark-compatible gateways reached
# through volcengine_seedance_base_url may report the same waiting state as
# "pending", so it is polled like "queued" instead of failing as unknown.
ACTIVE_STATUSES = frozenset({"queued", "pending", "running"})
SUPPORTED_RESOLUTIONS = frozenset({"480p", "720p", "1080p"})


@dataclass(frozen=True)
class SeedanceEndpoint:
    """固定计费配置，允许兼容网关适配报文，复用单次提交和有界轮询。"""

    provider_id: str
    display_name: str
    api_key: str = field(repr=False)
    tasks_url: str
    model: str
    resolution: str
    min_duration: int = 2
    max_duration: int = 30
    watermark: bool = False
    generate_audio: bool = False
    poll_interval: float = DEFAULT_POLL_INTERVAL_SECONDS
    run_timeout: float = DEFAULT_RUN_TIMEOUT_SECONDS
    retry_initial_404: bool = False

    def prepare_submission(self, payload: dict, headers: dict) -> None:
        payload["generate_audio"] = self.generate_audio

    def submission_id(self, body: dict) -> str:
        return str(body.get("id") or "").strip()

    def query_url(self, task_id: str) -> str:
        return f"{self.tasks_url}/{task_id}"

    def parse_task(self, body: dict, task_id: str) -> dict:
        return body


class VolcEngineSeedanceError(RuntimeError):
    """确定性的配置、请求或响应错误。"""

    def __init__(self, message: str, task_id: str = ""):
        super().__init__(message)
        # 只要远端任务已经创建，所有错误类型都统一携带任务 ID。上层无需
        # 根据异常子类分别维护恢复逻辑，WebUI/API 也能稳定展示排障依据。
        self.task_id = task_id


class VolcEngineSeedanceUnconfirmedTaskError(VolcEngineSeedanceError):
    """远端可能已创建付费任务，但本机无法确认其最终状态。"""

    def __init__(self, message: str, task_id: str = ""):
        super().__init__(message, task_id=task_id)


class VolcEngineSeedanceDownloadError(VolcEngineSeedanceError):
    """远端付费任务已成功，但生成的视频未能下载到本机。"""

    def __init__(self, message: str, task_id: str):
        super().__init__(message, task_id=task_id)


def get_api_key(settings: Mapping[str, Any] | None = None) -> str:
    """
    按明确且唯一的优先级读取方舟凭据。

    Seedance 专用配置优先级最高；唯一支持的运行时环境变量是语义明确的
    ``VOLCENGINE_ARK_API_KEY``。历史 ``volcengine_api_key`` 只作为共享配置
    兜底，避免已经接入方舟大模型的用户升级后必须重复填写同一把 Key。
    """
    settings = config.app if settings is None else settings
    configured = str(settings.get("volcengine_seedance_api_key", "") or "").strip()
    environment_key = os.getenv("VOLCENGINE_ARK_API_KEY", "").strip()
    shared_ark_key = str(settings.get("volcengine_api_key", "") or "").strip()
    return configured or environment_key or shared_ark_key


def is_enabled(settings: Mapping[str, Any] | None = None) -> bool:
    return bool(get_api_key(settings))


def _base_url() -> str:
    return str(
        config.app.get("volcengine_seedance_base_url", DEFAULT_BASE_URL)
        or DEFAULT_BASE_URL
    ).rstrip("/")


def _model_id() -> str:
    return str(
        config.app.get("volcengine_seedance_model", DEFAULT_MODEL_ID)
        or DEFAULT_MODEL_ID
    ).strip()


def _resolution() -> str:
    configured = config.app.get("volcengine_seedance_resolution", DEFAULT_RESOLUTION)
    value = str(configured).strip().lower()
    if value not in SUPPORTED_RESOLUTIONS:
        # 分辨率会直接影响付费任务的规格。无效值不能静默回退到最高默认
        # 分辨率。配置项缺失时由 get 使用默认值；一旦用户显式写入空值、
        # None、0 等非法值也必须报错，否则仍可能产生超出预期的费用。
        supported = ", ".join(sorted(SUPPORTED_RESOLUTIONS))
        raise VolcEngineSeedanceError(
            f"Unsupported Seedance resolution {value!r}; expected one of: {supported}"
        )
    return value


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


def _duration_bounds(settings=None) -> tuple[int, int]:
    settings = config.app if settings is None else settings

    def read(key: str, default: int) -> int:
        try:
            value = int(settings.get(key, default))
        except (TypeError, ValueError, OverflowError):
            # TOML accepts `inf`; int(inf) raises OverflowError, which is not
            # a provider error and would abort the task with a traceback.
            return default
        return value if value >= 1 else default

    minimum = read(
        "volcengine_seedance_min_duration", DEFAULT_MIN_DURATION_SECONDS
    )
    maximum = read(
        "volcengine_seedance_max_duration", DEFAULT_MAX_DURATION_SECONDS
    )
    return minimum, max(minimum, maximum)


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
    error = payload.get("error")
    if isinstance(error, dict):
        code = error.get("code") or payload.get("code")
        message = error.get("message") or payload.get("message")
    else:
        code = payload.get("code")
        message = payload.get("message") or error
    detail = ": ".join(str(item) for item in (code, message) if item not in (None, ""))
    return _redact_secret(detail or f"HTTP {_status_code(response)}", api_key)


def _is_retryable_error(error: Exception, retryable_codes: frozenset[int]) -> bool:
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
    return response is not None and _status_code(response) in retryable_codes


def _rendition_size(aspect: VideoAspect, resolution: str) -> tuple[int, int]:
    # 方舟的 480p 视频长边按编码对齐实际输出为 864，而不是数学换算得到的
    # 854；720p 和 1080p 分别按官方比例输出 1280、1920。本机真实调用已
    # 验证 480p 竖屏产物为 480x864。来源记录必须描述真实产物，否则后续
    # 审计或素材诊断会看到与文件不一致的尺寸。
    short_edge = {"480p": 480, "720p": 720, "1080p": 1080}[resolution]
    long_edge = {"480p": 864, "720p": 1280, "1080p": 1920}[resolution]
    if aspect == VideoAspect.portrait:
        return short_edge, long_edge
    if aspect == VideoAspect.square:
        return short_edge, short_edge
    return long_edge, short_edge


def generate_videos(
    search_term: str,
    minimum_duration: int,
    video_aspect: VideoAspect = VideoAspect.portrait,
    *,
    endpoint: SeedanceEndpoint | None = None,
) -> list[MaterialInfo]:
    """提交一个 Seedance 文生视频任务；默认仍采用原有方舟配置。"""
    api_key = endpoint.api_key if endpoint else get_api_key()
    provider_id = endpoint.provider_id if endpoint else "volcengine_seedance"
    display_name = endpoint.display_name if endpoint else "Volcano Engine Seedance"
    if not api_key:
        raise VolcEngineSeedanceError(
            f"{display_name} requires an API key"
            if endpoint
            else "Volcano Engine Seedance requires an Ark API key"
        )

    term = str(search_term or "").strip()
    if not term:
        # 空提示词可能来自上游脚本拆分异常。付费生成源不能把它提交到远端，
        # 否则即使接口接受请求，也只会得到无法使用且已经计费的视频。
        raise VolcEngineSeedanceError(f"{display_name} search term must not be empty")

    aspect = VideoAspect(video_aspect)
    try:
        requested_duration = max(int(minimum_duration), 1)
    except (TypeError, ValueError, OverflowError) as exc:
        raise VolcEngineSeedanceError(
            f"{display_name} clip duration must be a positive integer"
        ) from exc
    minimum, maximum = (
        (endpoint.min_duration, endpoint.max_duration) if endpoint else _duration_bounds()
    )
    duration = min(max(requested_duration, minimum), maximum)
    if duration != requested_duration:
        # 生成比请求更长不会影响成片：剪辑流程仍按片段时长裁剪；生成比请求
        # 更短只发生在请求超过模型上限时，此时也只能收敛到上限。其它付费视频源
        # 都会说明这次收敛，否则用户无法解释成片片段为何比配置值短。
        logger.info(
            f"{display_name} clip duration clamped to the configured model range: "
            f"requested={requested_duration}s, using={duration}s "
            f"(configured {minimum}-{maximum}s)"
        )
    resolution = endpoint.resolution if endpoint else _resolution()
    payload = {
        "model": endpoint.model if endpoint else _model_id(),
        "content": [{"type": "text", "text": term}],
        "ratio": aspect.value,
        "duration": duration,
        "resolution": resolution,
        "watermark": endpoint.watermark
        if endpoint else _config_bool("volcengine_seedance_watermark", False),
    }
    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
    }
    # 仅在创建任务时发送异步提交指令，查询不会继承这些请求头。
    submit_headers = headers.copy()
    if endpoint:
        endpoint.prepare_submission(payload, submit_headers)
    tasks_url = (
        endpoint.tasks_url if endpoint
        else f"{_base_url()}/contents/generations/tasks"
    )
    logger.info(
        f"generating video with {display_name}: "
        f"model={payload['model']}, term={term!r}, duration={duration}s"
    )

    # 提交接口不做自动重试：超时或 5xx 可能发生在付费任务已经创建之后，
    # 盲目重试会造成重复扣费。只有拿到明确拒绝响应时才判定为确定性失败。
    generation_progress.submitting(provider_id)
    try:
        response = trace_http_call(
            "POST", requests.post,
            tasks_url,
            json=payload,
            headers=submit_headers,
            proxies=config.proxy,
            verify=_tls_verify(),
            timeout=(30, 60),
            allow_redirects=False,
        )
    except Exception as exc:
        raise VolcEngineSeedanceUnconfirmedTaskError(
            f"{display_name} submission returned no response; a paid task may already "
            "exist remotely: "
            f"error={type(exc).__name__}, detail={_redact_secret(exc, api_key)}"
        ) from exc

    status_code = _status_code(response)
    if 300 <= status_code < 400:
        raise VolcEngineSeedanceUnconfirmedTaskError(
            f"{display_name} submission returned a redirect; the paid task state is "
            "unknown and the request was not replayed"
        )
    if status_code >= 500 or status_code == 408:
        raise VolcEngineSeedanceUnconfirmedTaskError(
            f"{display_name} submission failed with HTTP {status_code}; a paid task may "
            "already exist remotely"
        )
    if not 200 <= status_code < 300:
        raise VolcEngineSeedanceError(
            f"{display_name} video generation request rejected: "
            f"HTTP {status_code}, {_response_error(response, api_key)}"
        )
    try:
        body = response.json()
    except Exception as exc:
        raise VolcEngineSeedanceUnconfirmedTaskError(
            f"{display_name} submission returned an unreadable response; a paid task may "
            f"already exist remotely: error={type(exc).__name__}"
        ) from exc
    task_id = ""
    if isinstance(body, dict):
        task_id = endpoint.submission_id(body) if endpoint else str(body.get("id") or "").strip()
    if not task_id:
        raise VolcEngineSeedanceUnconfirmedTaskError(
            f"{display_name} accepted the submission without returning a task id"
        )
    logger.info(f"{display_name} task created: id={task_id}")

    poll_options = (
        {
            "run_timeout": endpoint.run_timeout,
            "poll_interval": endpoint.poll_interval,
            "endpoint": endpoint,
        }
        if endpoint else {}
    )
    task = _wait_for_task(
        task_id=task_id,
        tasks_url=tasks_url,
        headers=headers,
        api_key=api_key,
        **poll_options,
    )
    if task is None:
        return []
    content = task.get("content")
    video_url = content.get("video_url") if isinstance(content, dict) else None
    if not isinstance(video_url, str) or not video_url.startswith(("http://", "https://")):
        raise VolcEngineSeedanceError(
            f"{display_name} task succeeded without a downloadable video: id={task_id}",
            task_id=task_id,
        )

    rendition = {"id": task_id}
    if endpoint is None:
        width, height = _rendition_size(aspect, resolution)
        rendition.update(width=width, height=height)
    return [
        MaterialInfo(
            provider=provider_id,
            url=video_url,
            duration=duration,
            source_info={
                "provider": provider_id,
                "search_term": term,
                "asset_id": task_id,
                "rendition": rendition,
            },
        )
    ]


def _wait_for_task(
    *,
    task_id: str,
    tasks_url: str,
    headers: dict[str, str],
    api_key: str,
    run_timeout: float | None = None,
    poll_interval: float | None = None,
    endpoint: SeedanceEndpoint | None = None,
) -> dict[str, Any] | None:
    deadline = time.monotonic() + (
        run_timeout if run_timeout is not None else _bounded_float(
            "volcengine_seedance_run_timeout",
            DEFAULT_RUN_TIMEOUT_SECONDS,
            60.0,
            7200.0,
        )
    )
    poll_interval = (
        poll_interval if poll_interval is not None else _bounded_float(
            "volcengine_seedance_poll_interval",
            DEFAULT_POLL_INTERVAL_SECONDS,
            0.5,
            60.0,
        )
    )
    generation_progress.remote('', task_id)
    display_name = endpoint.display_name if endpoint else "Volcano Engine Seedance"
    query_url = endpoint.query_url(task_id) if endpoint else f"{tasks_url}/{task_id}"
    # 部分网关刚返回任务 ID 时查询节点还看不到任务。只在首次查到状态前
    # 对同一 ID 有限重查，沿用原有重试次数和截止时间。
    retryable_codes = RETRYABLE_STATUS_CODES
    if endpoint and endpoint.retry_initial_404:
        retryable_codes = retryable_codes | {404}
    consecutive_failures = 0
    while True:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise VolcEngineSeedanceUnconfirmedTaskError(
                f"{display_name} task is still running after the configured local wait "
                f"timeout: id={task_id}",
                task_id=task_id,
            )

        # requests 的 connect/read timeout 分别计时，因此各使用剩余总时间的
        # 一半。即使连接和读取都走到上限，单轮请求也不会有意超过总截止时间；
        # 网络库仍可能有极小调度误差，下一处 deadline 检查会阻止再次重试。
        phase_timeout = max(min(remaining / 2.0, 30.0), 0.001)
        try:
            response = trace_http_call(
                "GET", requests.get,
                query_url,
                headers=headers,
                proxies=config.proxy,
                verify=_tls_verify(),
                timeout=(phase_timeout, phase_timeout),
                allow_redirects=False,
            )
            status_code = _status_code(response)
            if status_code in retryable_codes:
                raise requests.exceptions.HTTPError(
                    f"HTTP {status_code}", response=response
                )
            if not 200 <= status_code < 300:
                raise VolcEngineSeedanceUnconfirmedTaskError(
                    f"{display_name} task status is unknown: "
                    f"http_status={status_code}, detail={_response_error(response, api_key)}",
                    task_id=task_id,
                )
            body = response.json()
            if not isinstance(body, dict):
                raise VolcEngineSeedanceUnconfirmedTaskError(
                    f"{display_name} task status response is malformed", task_id=task_id
                )
            if endpoint:
                body = endpoint.parse_task(body, task_id)
        except VolcEngineSeedanceUnconfirmedTaskError:
            raise
        except Exception as exc:
            if not _is_retryable_error(exc, retryable_codes):
                raise VolcEngineSeedanceUnconfirmedTaskError(
                    f"{display_name} polling failed and the paid task state is unknown: "
                    f"error={type(exc).__name__}, detail={_redact_secret(exc, api_key)}",
                    task_id=task_id,
                ) from exc

            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise VolcEngineSeedanceUnconfirmedTaskError(
                    f"{display_name} task is still running after the configured local wait "
                    f"timeout: id={task_id}",
                    task_id=task_id,
                ) from exc
            consecutive_failures += 1
            generation_progress.remote('', task_id, retrying=True)
            if consecutive_failures > MAX_POLL_RETRIES:
                raise VolcEngineSeedanceUnconfirmedTaskError(
                    f"{display_name} polling failed after retries; the paid task may still "
                    f"be running remotely: id={task_id}",
                    task_id=task_id,
                ) from exc
            delay = min(RETRY_BASE_SECONDS * consecutive_failures, remaining)
            logger.warning(
                f"{display_name} polling hit a transient error; retrying the same task: "
                f"id={task_id}, attempt={consecutive_failures}/{MAX_POLL_RETRIES}, "
                f"retry_in={delay:.1f}s"
            )
            time.sleep(delay)
            continue

        retryable_codes = RETRYABLE_STATUS_CODES
        consecutive_failures = 0
        status = str(body.get("status") or "").strip().lower()
        generation_progress.remote('', task_id, status)
        if status == "succeeded":
            return body
        if status in TERMINAL_FAILURE_STATUSES:
            raise VolcEngineSeedanceError(
                f"{display_name} task did not produce a video: "
                f"id={task_id}, status={status}, "
                f"detail={_redact_secret(body.get('error'), api_key)}",
                task_id=task_id,
            )
        if status not in ACTIVE_STATUSES:
            raise VolcEngineSeedanceUnconfirmedTaskError(
                f"{display_name} returned an unknown task status: id={task_id}, status={status!r}",
                task_id=task_id,
            )
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise VolcEngineSeedanceUnconfirmedTaskError(
                f"{display_name} task is still running after the configured local wait "
                f"timeout: id={task_id}",
                task_id=task_id,
            )
        time.sleep(min(poll_interval, remaining))
