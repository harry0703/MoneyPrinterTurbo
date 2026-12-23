from concurrent.futures import ThreadPoolExecutor
from contextvars import copy_context
from functools import partial
import math
import operator
import os
import random
import tempfile
import time
from pathlib import Path
from typing import Any, Callable, Iterable, List

import requests
from filelock import FileLock
from loguru import logger

from app.utils.request_logging import trace_http_call
from moviepy.video.io.VideoFileClip import VideoFileClip

from app.config import config
from app.models.schema import ImageMotion, MaterialInfo, VideoAspect, VideoConcatMode
from app.providers.material import coverr, image, pexels, pixabay, wavespeed
from app.providers.material.common import (
    _creator_info,
    _filter_materials_by_aspect,
    _get_tls_verify,
    _matches_video_aspect,
    _redact_request_error,
    _safe_public_url,
)
from app.providers.material.registry import MATERIAL_DOWNLOAD_SOURCES
from app.services import (
    aigei,
    codex_image,
    generation_progress,
    infistar_video,
    hiapi_video,
    jalapeno_video,
    material_cache,
    material_upload,
    metaso_minimax,
    modelflare_video,
    muapi,
    ofox,
    task_artifacts,
    useapi,
    video,
    video_orientation,
    imagineart_video,
    yir_video,
    pixelrouter_video,
    volcengine_seedance,
    wikimedia,
)
from app.services.material_billing import coverage_reached
from app.utils import logging_utils, utils

# A provider URL can point to an unexpectedly large object or never-ending stream.
# Short stock and generated clips should stay well below this conservative cap.
MAX_VIDEO_DOWNLOAD_BYTES = 512 * 1024 * 1024

# 默认保持串行，与旧版行为一致；有需要时可在配置中提高库存素材并发数。
_DEFAULT_MATERIAL_CONCURRENCY = 1
_AIGEI_DOWNLOAD_LOCK_COUNT = 32
# Retry an already-paid result, not the generation request itself.
GENERATED_VIDEO_MAX_DOWNLOAD_RETRIES = 2
_GENERATED_VIDEO_RETRY_BASE_SECONDS = 1.0
# In script-order mode, other results of the same keyword to try at once when a
# download fails. The limit keeps one unreachable file host from holding up the
# keywords after it; results left over are still used by later rounds.
_SCRIPT_ORDER_MAX_REPLACEMENTS = 2


def _get_material_concurrency() -> int:
    try:
        concurrency = int(config.app.get("material_concurrency", _DEFAULT_MATERIAL_CONCURRENCY))
    except (TypeError, ValueError):
        concurrency = _DEFAULT_MATERIAL_CONCURRENCY
    return max(1, min(8, concurrency))


def _material_source_record(item: MaterialInfo, local_path: str) -> dict[str, Any]:
    """
    为成功下载的素材生成轻量来源记录。

    ``source_info`` 可能来自缓存，甚至来自外部构造的 ``MaterialInfo``，因此
    不能原样写入。这里按白名单重新构造，只保留公开页面、业务标识和尺寸，
    并只记录本地文件名，避免用户目录或 Docker 挂载路径进入任务文件。
    """
    source = item.source_info if isinstance(item.source_info, dict) else {}
    record: dict[str, Any] = {
        "provider": str(item.provider or source.get("provider") or ""),
        "local_file": Path(local_path).name,
        "duration": item.duration,
    }

    search_term = source.get("search_term")
    asset_id = source.get("asset_id")
    source_page = _safe_public_url(source.get("source_page"))
    if isinstance(search_term, str) and search_term.strip():
        record["search_term"] = search_term.strip()
    if asset_id not in (None, ""):
        record["asset_id"] = str(asset_id)
    if source_page:
        record["source_page"] = source_page

    creator = _creator_info(source.get("creator"))
    if creator:
        record["creator"] = creator

    license_value = source.get("license")
    if isinstance(license_value, str) and license_value.strip():
        record["license"] = license_value.strip()

    raw_rendition = source.get("rendition")
    if isinstance(raw_rendition, dict):
        rendition = {}
        for field in ("id", "width", "height", "size_bytes"):
            value = raw_rendition.get(field)
            if value not in (None, ""):
                rendition[field] = str(value) if field == "id" else value
        if rendition:
            record["rendition"] = rendition
    return record


def _persist_material_sources(
    task_id: str,
    material_sources: list[dict[str, Any]],
) -> None:
    """
    将当前实际下载成功的素材来源补充到任务清单。

    任务记录是辅助能力，不能改变视频下载函数的返回值，也不能因为写盘失败
    中断成片主流程。``patch_script_data`` 会负责原子替换和异常日志；这里仅在
    成功后记录数量，便于确认任务追溯信息是否已经落盘。
    """
    try:
        saved = task_artifacts.patch_script_data(
            task_id,
            material_sources=material_sources,
        )
        if saved:
            logger.info(
                f"saved material source records: "
                f"task_id={task_id}, count={len(material_sources)}"
            )
    except Exception as exc:
        # task_artifacts 自身已经按失败降级设计，这里仍保留最后一道隔离，
        # 防止未来实现调整或目录解析异常意外影响素材下载返回值。
        logger.warning(
            "failed to persist material source records: "
            f"task_id={task_id}, error={type(exc).__name__}, detail={exc}"
        )


def _save_generated_video_with_retry(
    video_url: str,
    save_dir: str,
    provider: str,
    request_headers: dict[str, str] | None = None,
) -> str:
    """
    下载已经付费生成的产物，失败时优先重试同一个地址。

    重新生成一次远端任务的代价是再付一次费，所以下载抖动必须先在原地址上
    做有限次退避重试，重试耗尽后由调用方报告可恢复的付费任务失败。
    """
    for attempt in range(GENERATED_VIDEO_MAX_DOWNLOAD_RETRIES + 1):
        try:
            # request_headers is only set for links that need credentials,
            # such as a Google Vids file served through useapi.net.
            extra = {"request_headers": request_headers} if request_headers else {}
            saved_video_path = save_video(video_url=video_url, save_dir=save_dir, **extra)
            if saved_video_path:
                return saved_video_path
            failure_detail = "empty result"
        except Exception as e:
            if request_headers or str(video_url).startswith(useapi.DEFAULT_BASE_URL):
                # A useapi.net media link carries the account email in its
                # path, and the exception text can repeat that path; log only
                # the error type.
                failure_detail = f"error={type(e).__name__}"
            else:
                failure_detail = (
                    f"error={type(e).__name__}, "
                    f"detail={_redact_request_error(e, video_url)}"
                )
            failure_detail = useapi.mask_emails(failure_detail)
        if attempt >= GENERATED_VIDEO_MAX_DOWNLOAD_RETRIES:
            break
        delay = _GENERATED_VIDEO_RETRY_BASE_SECONDS * (attempt + 1)
        logger.warning(
            "failed to download generated video, retry the same url: "
            f"provider={provider}, "
            f"attempt={attempt + 1}/{GENERATED_VIDEO_MAX_DOWNLOAD_RETRIES}, "
            f"{failure_detail}, retry_in={delay:.1f}s"
        )
        time.sleep(delay)
    logger.error(
        "failed to download generated video after "
        f"{GENERATED_VIDEO_MAX_DOWNLOAD_RETRIES + 1} attempts: "
        f"provider={provider}, {failure_detail}"
    )
    return ""


def _get_downloaded_video_duration(video_path: str) -> float:
    """Read the usable duration from the downloaded media file."""
    clip = None
    try:
        clip = VideoFileClip(video_path)
        duration = float(clip.duration or 0)
    except Exception as exc:
        raise ValueError(
            f"downloaded video duration could not be measured: {video_path}"
        ) from exc
    finally:
        if clip is not None:
            try:
                clip.close()
            except Exception as close_error:
                logger.warning(
                    "failed to close downloaded video after duration probe: "
                    f"path={video_path}, error={type(close_error).__name__}, "
                    f"detail={close_error}"
                )
    if not math.isfinite(duration) or duration <= 0:
        raise ValueError(
            f"downloaded video duration is not positive and finite: {video_path}"
        )
    return duration


# requests 流式下载期间不产生任何日志。慢速网络下单个 4K 素材要下载数分钟，
# 任务看起来像卡死。超过这个间隔仍未下完时记录已下载大小和速度；间隔内
# 完成的小文件不产生额外日志，避免刷屏。
_DOWNLOAD_HEARTBEAT_SECONDS = 15.0
_BYTES_PER_MEGABYTE = 1024 * 1024


def _describe_download_progress(
    downloaded_bytes: int, declared_size: int, elapsed_seconds: float
) -> str:
    """把下载进度整理成一段日志文字；服务器未声明大小时不给百分比。"""
    downloaded_mb = downloaded_bytes / _BYTES_PER_MEGABYTE
    speed = downloaded_mb / elapsed_seconds if elapsed_seconds > 0 else 0.0
    if declared_size > 0:
        percent = min(100, round(downloaded_bytes * 100 / declared_size))
        return (
            f"{downloaded_mb:.1f} of {declared_size / _BYTES_PER_MEGABYTE:.1f} MB "
            f"({percent}%), {speed:.2f} MB/s"
        )
    return f"{downloaded_mb:.1f} MB, {speed:.2f} MB/s"


def _is_valid_video_file(video_path: str) -> bool:
    """Return whether a video satisfies the cache publication contract."""
    clip = None
    try:
        # Decode the complete stream first. Unlike MoviePy's metadata probe,
        # this validator distinguishes confirmed bad media from an FFmpeg
        # execution failure through MaterialUploadError/MaterialServiceError.
        material_upload._validate_video(video_path)
    except material_upload.MaterialServiceError:
        raise
    except material_upload.MaterialUploadError as exc:
        logger.warning(f"invalid video file: {video_path} => {str(exc)}")
        return False
    except Exception as exc:
        raise material_upload.MaterialServiceError(
            "unexpected failure while validating video content"
        ) from exc

    try:
        clip = VideoFileClip(video_path)
        duration = clip.duration
        fps = clip.fps
        return bool(duration > 0 and fps > 0)
    except Exception as exc:
        # Complete decoding already succeeded. A MoviePy failure at this point
        # is an unavailable metadata probe (for example, its configured FFmpeg
        # executable is missing), not proof that the cached bytes are corrupt.
        raise material_upload.MaterialServiceError(
            "failed to probe video metadata"
        ) from exc
    finally:
        if clip is not None:
            try:
                clip.close()
            except Exception as close_error:
                logger.warning(
                    f"failed to close video clip: {video_path}, "
                    f"error: {str(close_error)}"
                )


def save_video(
    video_url: str,
    save_dir: str = "",
    request_headers: dict[str, str] | None = None,
    *,
    resolve_url: Callable[[], str] | None = None,
) -> str:
    generation_progress.downloading()
    if not save_dir:
        save_dir = utils.storage_dir("cache_videos")

    os.makedirs(save_dir, exist_ok=True)

    # Query parameters can identify the asset itself (for example,
    # /download?file_id=123). Dropping the query makes unrelated paid videos
    # share one cache entry and silently reuse the first scene. Fragments are
    # not sent in HTTP requests, so they do not affect the downloaded bytes.
    url_hash = utils.md5(video_url.split("#", 1)[0])
    video_id = f"vid-{url_hash}"
    video_path = f"{save_dir}/{video_id}.mp4"

    # A nonempty path can still be a truncated file left by an older release,
    # a manual copy, or storage corruption. Validate it before declaring a hit
    # so the cache can repair itself instead of failing on every later render.
    try:
        cached_stat = os.stat(video_path)
    except FileNotFoundError:
        cached_stat = None
    if cached_stat is not None and cached_stat.st_size > 0:
        generation_progress.verifying()
        try:
            cached_video_is_valid = _is_valid_video_file(video_path)
        except material_upload.MaterialServiceError as exc:
            # Do not destroy the only local copy because the validation service
            # is temporarily unavailable. Reusing the existing nonempty cache
            # preserves the pre-validation behavior and avoids an unrecoverable
            # download attempt when a signed source URL has expired.
            logger.warning(
                f"video cache validation unavailable; preserving existing file: "
                f"{video_path} => {str(exc)}"
            )
            return video_path
        if cached_video_is_valid:
            logger.info(f"video already exists: {video_path}")
            return video_path

        logger.warning(f"discarding invalid cached video: {video_path}")
        try:
            current_stat = os.stat(video_path)
            cached_identity = (
                cached_stat.st_dev,
                cached_stat.st_ino,
                cached_stat.st_size,
                cached_stat.st_mtime_ns,
            )
            current_identity = (
                current_stat.st_dev,
                current_stat.st_ino,
                current_stat.st_size,
                current_stat.st_mtime_ns,
            )
            # Do not delete a valid replacement published by another worker
            # while this process was validating the stale entry.
            if current_identity == cached_identity:
                os.remove(video_path)
        except FileNotFoundError:
            pass

    # 付费素材使用稳定标识查本地缓存，只有缓存缺失才调用会扣费的取链接口。
    download = requests.get
    if resolve_url is not None:
        video_url = resolve_url()
    else:
        # 爱给网的临时地址完整保留用于下载，跳过诊断日志里的 URL 字段。
        download = partial(trace_http_call, "GET", download)

    headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/115.0.0.0 Safari/537.36"
    }
    if request_headers:
        headers.update(request_headers)

    # A nonempty file is treated as a cache hit above. Keep the final path
    # unpublished until the complete download has passed media validation, so a
    # failed download cannot poison this or another concurrent task's cache.
    temp_path = ""
    try:
        with tempfile.NamedTemporaryFile(
            mode="wb",
            prefix=f".{video_id}-",
            suffix=".mp4",
            dir=save_dir,
            delete=False,
        ) as temp_file:
            temp_path = temp_file.name
            with download(
                video_url,
                headers=headers,
                proxies=config.proxy,
                verify=_get_tls_verify(),
                timeout=(60, 240),
                stream=True,
            ) as response:
                response.raise_for_status()
                headers = getattr(response, "headers", {}) or {}
                try:
                    declared_size = int(headers.get("Content-Length", ""))
                except (TypeError, ValueError):
                    declared_size = 0
                if declared_size > MAX_VIDEO_DOWNLOAD_BYTES:
                    raise ValueError("video download exceeds 512 MB limit")

                downloaded_bytes = 0
                started_at = time.monotonic()
                last_report_at = started_at
                for chunk in response.iter_content(chunk_size=1024 * 1024):
                    if chunk:
                        downloaded_bytes += len(chunk)
                        if downloaded_bytes > MAX_VIDEO_DOWNLOAD_BYTES:
                            raise ValueError("video download exceeds 512 MB limit")
                        temp_file.write(chunk)
                        now = time.monotonic()
                        if now - last_report_at >= _DOWNLOAD_HEARTBEAT_SECONDS:
                            last_report_at = now
                            generation_progress.downloading(downloaded_bytes, declared_size)
                            # 只记录缓存文件名：下载地址可能带签名或密钥。
                            logger.info(
                                f"downloading video {video_id}.mp4: "
                                + _describe_download_progress(
                                    downloaded_bytes,
                                    declared_size,
                                    now - started_at,
                                )
                            )

        if os.path.getsize(temp_path) == 0:
            return ""

        generation_progress.verifying()
        if not _is_valid_video_file(temp_path):
            return ""

        os.replace(temp_path, video_path)
        temp_path = ""
        return video_path
    finally:
        if temp_path:
            try:
                os.remove(temp_path)
            except FileNotFoundError:
                pass
            except OSError as remove_error:
                logger.warning(
                    f"failed to remove temporary video file: {temp_path}, "
                    f"error: {str(remove_error)}"
                )


def _render_openai_image_video(
    image_path: str, clip_duration: int, image_motion: ImageMotion = ImageMotion.zoom
) -> str:
    """
    把生成的图片渲染成 mp4 片段，复用 local 素材的"图片 → 动态片段"管线。

    渲染失败返回空字符串，由调用方停止后续付费请求。
    """
    try:
        return video.render_image_zoom_video(
            image_path, clip_duration, image_motion=image_motion
        )
    except Exception as e:
        logger.error(
            "failed to render generated image as a video clip: "
            f"image={image_path}, error={type(e).__name__}, detail={e}"
        )
        return ""


def _download_videos_openai_image_on_demand(
    *,
    task_id: str,
    search_terms: List[str],
    video_aspect: VideoAspect,
    audio_duration: float,
    max_clip_duration: int,
    material_directory: str,
    clip_speed: float = 1.0,
    image_motion: ImageMotion = ImageMotion.zoom,
    image_generator: Callable[..., List[MaterialInfo]] | None = None,
    provider: str = "openai_image",
    codex_image_context=None,
) -> List[str]:
    """
    按脚本片段顺序逐张生成 OpenAI 兼容文生图素材，凑够所需总时长立即停止。

    与 WaveSpeed 按需生成同一付费安全语义：文生图按张计费，先全量生成再
    挑选会为用不到的画面付费。每张图片生成后立即渲染成 mp4 片段并累计
    有效时长（与库存流程一致，按片段时长封顶），累计达到所需配音时长后
    不再发起新的付费请求。明确拒绝的单张图片可跳过；请求结果不明、付费
    结果下载失败或本地渲染失败时必须终止任务，避免后续关键词再次计费。
    """
    # 直接调用素材服务也要在付费请求前校验，不能生成后才发现效果参数无效。
    image_motion = ImageMotion(image_motion)
    if not material_directory:
        # 生成图片按任务计费且不可复用，默认落在任务目录便于追溯。
        material_directory = utils.task_dir(task_id)

    video_paths: List[str] = []
    material_sources: list[dict[str, Any]] = []
    total_duration = 0.0

    # 非正数配音时长会让"累计达到所需时长"的判断失去意义，直接空手返回，
    # 避免为不可能凑够的任务持续按张付费（与 Seedance 预检语义一致）。
    try:
        required_duration = float(audio_duration)
    except (TypeError, ValueError, OverflowError):
        required_duration = 0.0
    if not math.isfinite(required_duration) or required_duration <= 0:
        logger.warning(
            "skip image generation because required audio duration is "
            f"not finite and positive: duration={audio_duration}"
        )
        _persist_material_sources(task_id, material_sources)
        return video_paths

    try:
        clip_duration = int(max_clip_duration)
    except (TypeError, ValueError, OverflowError) as exc:
        raise ValueError("image clip duration must be a positive integer") from exc
    if clip_duration <= 0:
        raise ValueError("image clip duration must be a positive integer")

    if image_generator is None:
        image_generator = image.generate_images_openai
    generation_options = {}
    if provider == "codex_image":
        try:
            codex_image_context = (
                codex_image_context
                if codex_image_context is not None
                else codex_image.capture_context()
            )
            codex_image.assert_current(codex_image_context)
        except codex_image.CodexImageError as error:
            raise image.CodexImageMaterialError(error) from None
        generation_options["context"] = codex_image_context

    for search_term in search_terms:
        try:
            items = image_generator(
                search_term=search_term,
                minimum_duration=clip_duration,
                video_aspect=video_aspect,
                save_dir=material_directory,
                **generation_options,
            )
        except image.OpenAIImagePaidResultError:
            _persist_material_sources(task_id, material_sources)
            raise
        for item in items:
            video_file = _render_openai_image_video(
                item.url, clip_duration, image_motion=image_motion
            )
            if not video_file:
                _persist_material_sources(task_id, material_sources)
                if provider == "codex_image":
                    raise image.CodexImageMaterialError(
                        codex_image.CodexImageError("codex.image.render_failed")
                    )
                raise image.OpenAIImagePaidResultError(
                    "generated image could not be rendered locally"
                )
            if provider == "codex_image":
                try:
                    codex_image.assert_current(codex_image_context)
                except codex_image.CodexImageError as error:
                    _persist_material_sources(task_id, material_sources)
                    raise image.CodexImageMaterialError(error) from None
            logger.info(f"image material rendered: {video_file}")
            video_paths.append(video_file)
            try:
                material_sources.append(_material_source_record(item, video_file))
            except Exception as source_error:
                # 与库存源一致：来源记录异常不能把已经付费生成并成功渲染的
                # 素材当作失败，更不能阻断视频生成。
                logger.warning(
                    "failed to prepare generated material source record: "
                    f"provider={provider}, "
                    f"error={type(source_error).__name__}, detail={source_error}"
                )
            total_duration += _first_clip_duration(item, clip_duration, clip_speed)
            # 恰好凑够时立即停，内外两处使用相同的覆盖判断。
            if coverage_reached(total_duration, required_duration):
                break
        if coverage_reached(total_duration, required_duration):
            logger.info(
                "generated image materials cover the required duration, stop "
                f"generating more images: generated={total_duration:.1f}s, "
                f"required={required_duration:.1f}s"
            )
            break

    logger.success(f"generated and rendered {len(video_paths)} image materials")
    _persist_material_sources(task_id, material_sources)
    return video_paths


def _search_videos_with_cache(
    provider: str,
    search_videos: Callable[..., List[MaterialInfo]],
    search_term: str,
    minimum_duration: int,
    video_aspect: VideoAspect,
) -> List[MaterialInfo]:
    """
    统一处理三个在线素材源的 24 小时搜索缓存。

    缓存只包裹搜索 API，不改变后续视频下载与去重逻辑。远端返回空列表时不写
    缓存，因为现有 provider 接口使用空列表同时表示“没有结果”和“请求失败”；
    在两者尚未拆分为明确结果类型前，宁可下次重试，也不能把临时故障缓存一天。
    """
    cache_args = {
        "provider": provider,
        "search_term": search_term,
        "minimum_duration": minimum_duration,
        "video_aspect": video_aspect,
    }

    def load_cache_safely() -> List[MaterialInfo] | None:
        try:
            return material_cache.load_material_search_cache(**cache_args)
        except Exception as exc:
            # 缓存是可选优化，任何缓存实现异常都必须按未命中处理，不能阻断
            # Pexels、Pixabay 或 Coverr 的正常远端搜索。
            logger.warning(
                "material search cache read failed, continue with remote search: "
                f"provider={provider}, error={type(exc).__name__}, detail={exc}"
            )
            return None

    def load_matching_cache() -> tuple[List[MaterialInfo] | None, int]:
        cached_items = load_cache_safely()
        if cached_items is None:
            return None, 0

        filtered_cached_items = _filter_materials_by_aspect(
            cached_items,
            video_aspect,
        )
        ignored_count = len(cached_items) - len(filtered_cached_items)
        if ignored_count:
            # 旧版本缓存可能混入其它方向的素材。即使仍有少量可用条目，也要刷新
            # 完整候选集，否则在缓存有效期内会反复使用同一批少量视频。
            return None, ignored_count
        return filtered_cached_items, 0

    cached_items, ignored_count = load_matching_cache()
    if cached_items is not None:
        return cached_items
    if ignored_count:
        logger.info(
            "material search cache contains mismatched orientations, "
            f"refresh from provider: provider={provider}, term={search_term!r}, "
            f"ignored={ignored_count}"
        )

    cache_lock = material_cache.get_material_search_cache_lock(**cache_args)
    with cache_lock:
        # 等待相同搜索条件的线程完成后再次读取，避免多个 API 任务在首次缓存
        # 未命中时同时请求远端，降低第三方接口限流和风控触发概率。
        cached_items, _ = load_matching_cache()
        if cached_items is not None:
            return cached_items

        items = search_videos(
            search_term=search_term,
            minimum_duration=minimum_duration,
            video_aspect=video_aspect,
        )
        # Provider 正常会写入当前关键词，但测试替身、第三方扩展或旧实现可能
        # 遗漏或携带错误值。缓存读取会根据缓存键恢复该字段，因此远端结果也在
        # 同一入口校正，保证首次搜索与缓存命中的任务来源记录保持一致。
        for item in items:
            if isinstance(item.source_info, dict):
                item.source_info = dict(item.source_info)
                item.source_info["search_term"] = search_term
        if items:
            try:
                material_cache.save_material_search_cache(
                    **cache_args,
                    items=items,
                )
            except Exception as exc:
                logger.warning(
                    "material search cache write failed, use remote results: "
                    f"provider={provider}, error={type(exc).__name__}, detail={exc}"
                )
        return items


def _search_terms_in_parallel(
    search_terms: List[str],
    search_videos: Callable[[str, int, VideoAspect], List[MaterialInfo]],
    minimum_duration: int,
    video_aspect: VideoAspect,
) -> list[tuple[str, List[MaterialInfo]]]:
    """并行搜索关键词，失败的关键词返回空结果，不阻断其它素材。"""
    if not search_terms:
        return []

    workers = min(_get_material_concurrency(), len(search_terms))
    if workers == 1:
        results = []
        for search_term in search_terms:
            try:
                items = search_videos(
                    search_term=search_term,
                    minimum_duration=minimum_duration,
                    video_aspect=video_aspect,
                )
            except aigei.AigeiError:
                raise
            except Exception as exc:
                logger.error(
                    "failed to search material videos: "
                    f"search_term={search_term!r}, "
                    f"error={type(exc).__name__}, detail={exc}"
                )
                items = []
            logger.info(f"found {len(items)} videos for '{search_term}'")
            results.append((search_term, items))
        return results

    futures = {}
    with ThreadPoolExecutor(
        max_workers=workers,
        thread_name_prefix="material-search",
    ) as executor:
        for search_term in search_terms:
            futures[executor.submit(
                copy_context().run,
                logging_utils.bind_log_scope(search_videos),
                search_term,
                minimum_duration,
                video_aspect,
            )] = search_term

        results = []
        for future in futures:
            search_term = futures[future]
            try:
                items = future.result()
            except aigei.AigeiError:
                raise
            except Exception as exc:
                logger.error(
                    "failed to search material videos: "
                    f"search_term={search_term!r}, "
                    f"error={type(exc).__name__}, detail={exc}"
                )
                items = []
            logger.info(f"found {len(items)} videos for '{search_term}'")
            results.append((search_term, items))
        return results


def _report_material_downloaded(
    position: int,
    total: int,
    item: MaterialInfo,
    saved_video_path: str,
    on_downloaded: Callable[[MaterialInfo], None] | None,
) -> None:
    """
    记录一个素材已下载完成，并通知调用方更新进度。

    始终在发起下载的线程里调用，逐文件日志和进度更新不依赖下载并发数。
    """
    description = os.path.basename(saved_video_path)
    try:
        size_mb = os.path.getsize(saved_video_path) / _BYTES_PER_MEGABYTE
        description += f" ({size_mb:.1f} MB)"
    except OSError:
        # 文件大小只是辅助信息，读不到时不影响下载结果。
        pass
    logger.info(f"downloaded material {position}/{total}: {description}")
    if on_downloaded is None:
        return
    try:
        on_downloaded(item)
    except Exception as exc:
        # 进度只是展示信息。回调失败（例如状态后端暂时不可用）不能让已经
        # 成功下载的素材作废，更不能中断整个任务。
        logger.warning(
            "failed to report material download progress: "
            f"error={type(exc).__name__}, detail={exc}"
        )


def _first_clip_duration(
    item: MaterialInfo, max_clip_duration: int, clip_speed: float
) -> float:
    """
    Return the seconds of the final video that the first clip of a stock video fills.

    combine_videos() cuts each clip from ``max_clip_duration * clip_speed`` seconds
    of the source and plays it at ``clip_speed``. A video shorter than that is a
    single clip of ``item.duration / clip_speed`` seconds: at 2x, a 6 s video fills
    3 s, not a whole 5 s clip. Both concat modes play one clip of every video
    before they play a second clip of any video.
    """
    return utils.clip_playback_duration(item.duration, max_clip_duration, clip_speed)


def _covered_duration_reporter(
    progress_callback: Callable[[float], None] | None,
    required_duration: float,
    max_clip_duration: int,
    clip_speed: float = 1.0,
) -> Callable[[MaterialInfo], None] | None:
    """
    生成逐素材回调：把“已覆盖的配音时长”换算成 0~1 的下载进度。

    口径与下载循环的停止条件一致——每个素材最多贡献一个片段时长，覆盖到
    所需时长即完成，因此超出部分封顶为 1.0。没有进度回调时返回 None。
    """
    if progress_callback is None:
        return None
    covered_duration = 0.0

    def report(item: MaterialInfo) -> None:
        nonlocal covered_duration
        covered_duration += _first_clip_duration(item, max_clip_duration, clip_speed)
        fraction = 1.0
        if required_duration > 0:
            fraction = min(1.0, covered_duration / required_duration)
        progress_callback(fraction)

    return report


def search_videos_wikimedia(
    search_term: str,
    minimum_duration: int,
    video_aspect: VideoAspect = VideoAspect.portrait,
) -> List[MaterialInfo]:
    """Search Public Domain and CC0 videos on Wikimedia Commons (no API key required)."""
    return wikimedia.search_videos(
        search_term=search_term,
        minimum_duration=minimum_duration,
        video_aspect=video_aspect,
        verify=_get_tls_verify(),
    )


def _item_request_headers(item: MaterialInfo) -> dict[str, str] | None:
    if str(item.provider or "").strip().lower() == "wikimedia":
        return wikimedia.request_headers()
    return None





def _merge_wikimedia_images_by_script_order(
    *,
    search_terms: List[str],
    video_aspect: VideoAspect,
    audio_duration: float,
    max_clip_duration: int,
    clip_speed: float,
    material_directory: str,
    task_id: str,
    image_motion: ImageMotion,
    video_paths: List[str],
    material_sources: list[dict[str, Any]],
    on_downloaded: Callable[[MaterialInfo], None] | None = None,
) -> tuple[List[str], list[dict[str, Any]], float]:
    """Fill missing script-order clips with Wikimedia images at keyword positions."""
    image_dir = material_directory or utils.task_dir(task_id)
    os.makedirs(image_dir, exist_ok=True)
    verify = _get_tls_verify()
    motion = ImageMotion(image_motion)

    per_term: dict[str, list[dict[str, Any]]] = {}
    extras: list[dict[str, Any]] = []
    term_set = set(search_terms)
    path_by_name = {Path(p).name: p for p in video_paths}
    for rec in material_sources:
        if not isinstance(rec, dict):
            continue
        term = rec.get("search_term")
        if isinstance(term, str) and term in term_set:
            per_term.setdefault(term, []).append(rec)
            name = str(rec.get("local_file") or "")
            if name and name not in path_by_name:
                candidate = os.path.join(image_dir, name)
                if os.path.exists(candidate):
                    path_by_name[name] = candidate
        else:
            extras.append(rec)

    def clip_dur_for_rec(rec: dict[str, Any]) -> float:
        return _first_clip_duration(
            MaterialInfo(
                provider=str(rec.get("provider") or "wikimedia"),
                url="",
                duration=float(rec.get("duration") or 0),
            ),
            max_clip_duration,
            clip_speed,
        )

    # Rebuild existing records in script-term round-robin order.
    term_pos = {t: 0 for t in per_term}
    slot_records: list[list[dict[str, Any]]] = [[] for _ in search_terms]
    made_progress = True
    while made_progress:
        made_progress = False
        for idx, term in enumerate(search_terms):
            items = per_term.get(term, [])
            pos = term_pos.get(term, 0)
            if pos < len(items):
                slot_records[idx].append(items[pos])
                term_pos[term] = pos + 1
                made_progress = True

    term_counts = [len(items) for items in slot_records]
    total_duration = sum(clip_dur_for_rec(r) for items in slot_records for r in items)

    seen_urls: set[str] = set()
    for items in slot_records:
        for rec in items:
            url = rec.get("url") or rec.get("source_page")
            if isinstance(url, str) and url:
                seen_urls.add(url)

    candidate_groups: list[list[MaterialInfo]] = []
    for term in search_terms:
        try:
            hits = wikimedia.search_images(term, video_aspect=video_aspect, verify=verify) or []
        except Exception:
            hits = []
        candidate_groups.append(hits)

    # Track the next image candidate per term separately from the filled-slot
    # counts: existing videos occupy slots but must not skip over image
    # candidates (e.g. counts [0, 2] previously jumped past term 0's image).
    image_pos = [0 for _ in search_terms]
    # Also keep filling while any term still has no clip at all, even if later
    # terms already cover the narration: an empty early slot must get its
    # image chance before extra clips from later terms consume the timeline.
    while total_duration <= audio_duration or any(
        term_counts[i] == 0 and image_pos[i] < len(candidate_groups[i])
        for i in range(len(search_terms))
    ):
        candidate_indices = [
            i
            for i in range(len(search_terms))
            if image_pos[i] < len(candidate_groups[i])
        ]
        if not candidate_indices:
            break
        # Fill the earliest gap first; ties keep script order.
        idx = min(candidate_indices, key=lambda i: (term_counts[i], i))
        group = candidate_groups[idx]
        item = group[image_pos[idx]]
        image_pos[idx] += 1
        if item.url in seen_urls:
            continue
        seen_urls.add(item.url)
        img_path = wikimedia.download_image(item.url, image_dir, verify=verify)
        if not img_path:
            continue
        effective_clip_dur = max(1, int(max_clip_duration))
        try:
            rendered_mp4 = video.render_image_zoom_video(
                img_path, effective_clip_dur, image_motion=motion
            )
        except Exception as exc:
            logger.warning(
                "failed to render wikimedia image clip: "
                f"image={img_path}, error={type(exc).__name__}, detail={exc}"
            )
            continue
        if not rendered_mp4:
            continue
        item.duration = effective_clip_dur
        rec = _material_source_record(item, rendered_mp4)
        rec["search_term"] = search_terms[idx]
        slot_records[idx].append(rec)
        path_by_name[Path(rendered_mp4).name] = rendered_mp4
        if on_downloaded is not None:
            on_downloaded(item)
        term_counts[idx] += 1
        total_duration += _first_clip_duration(item, max_clip_duration, clip_speed)

    ordered_sources: list[dict[str, Any]] = []
    max_len = max((len(items) for items in slot_records), default=0)
    for i in range(max_len):
        for items in slot_records:
            if i < len(items):
                ordered_sources.append(items[i])
    ordered_sources.extend(extras)

    rebuilt_paths: List[str] = []
    for rec in ordered_sources:
        name = str(rec.get("local_file") or "")
        p = path_by_name.get(name)
        if not p and name:
            candidate = os.path.join(image_dir, name)
            if os.path.exists(candidate):
                p = candidate
                path_by_name[name] = candidate
        if p:
            rebuilt_paths.append(p)
    if not rebuilt_paths and video_paths:
        rebuilt_paths = video_paths
        ordered_sources = material_sources
    return rebuilt_paths, ordered_sources, total_duration

def _fill_wikimedia_images(
    *,
    search_terms: List[str],
    video_aspect: VideoAspect,
    audio_duration: float,
    max_clip_duration: int,
    clip_speed: float,
    material_directory: str,
    task_id: str,
    image_motion: ImageMotion,
    match_script_order: bool,
    video_paths: List[str],
    material_sources: list[dict[str, Any]],
    total_duration: float,
    on_downloaded: Callable[[MaterialInfo], None] | None = None,
) -> float:
    """Fill remaining duration with Ken Burns clips from Wikimedia Commons images."""
    if not search_terms or total_duration > audio_duration:
        return total_duration

    image_dir = material_directory or utils.task_dir(task_id)
    os.makedirs(image_dir, exist_ok=True)
    verify = _get_tls_verify()
    candidate_groups: list[list[MaterialInfo]] = []
    for term in search_terms:
        hits = wikimedia.search_images(
            term, video_aspect=video_aspect, verify=verify
        )
        if hits:
            candidate_groups.append(hits)

    if not candidate_groups:
        return total_duration

    ordered_candidates: list[MaterialInfo] = []
    seen_urls: set[str] = set()
    if match_script_order:
        max_len = max(len(group) for group in candidate_groups)
        for idx in range(max_len):
            for group in candidate_groups:
                if idx < len(group) and group[idx].url not in seen_urls:
                    seen_urls.add(group[idx].url)
                    ordered_candidates.append(group[idx])
    else:
        for group in candidate_groups:
            for item in group:
                if item.url not in seen_urls:
                    seen_urls.add(item.url)
                    ordered_candidates.append(item)

    motion = ImageMotion(image_motion)
    effective_clip_dur = max(1, int(max_clip_duration))
    for item in ordered_candidates:
        if total_duration > audio_duration:
            break
        img_path = wikimedia.download_image(
            item.url, image_dir, verify=verify
        )
        if not img_path:
            continue
        try:
            rendered_mp4 = video.render_image_zoom_video(
                img_path, effective_clip_dur, image_motion=motion
            )
        except Exception as exc:
            logger.warning(
                "failed to render wikimedia image clip: "
                f"image={img_path}, error={type(exc).__name__}, detail={exc}"
            )
            continue
        if not rendered_mp4:
            continue
        item.duration = effective_clip_dur
        video_paths.append(rendered_mp4)
        try:
            material_sources.append(_material_source_record(item, rendered_mp4))
        except Exception as source_error:
            logger.warning(
                "failed to prepare wikimedia image source record: "
                f"error={type(source_error).__name__}, detail={source_error}"
            )
        if on_downloaded is not None:
            on_downloaded(item)
        total_duration += _first_clip_duration(item, max_clip_duration, clip_speed)

    return total_duration


def _download_materials_in_parallel(
    materials: List[tuple[str, MaterialInfo]],
    material_directory: str,
    on_downloaded: Callable[[MaterialInfo], None] | None = None,
    save_paid_material: Callable[[MaterialInfo, str], str] | None = None,
    on_paid_failure: Callable[[list[tuple[str, MaterialInfo, str]]], None] | None = None,
) -> list[tuple[str, MaterialInfo, str]]:
    """
    并行下载一轮素材，保留调用方传入的候选顺序。

    每个素材下载成功后记录一条日志并调用 ``on_downloaded``，调用方据此更新
    任务进度。回调和日志都发生在调用本函数的线程里。
    """
    if not materials:
        return []

    total = len(materials)
    if save_paid_material is not None:
        # 正式取链可能已扣费；一旦状态不明或文件保存失败，立即结束本轮。
        downloaded = []
        try:
            for position, (search_term, item) in enumerate(materials, start=1):
                saved_path = save_paid_material(item, material_directory)
                if saved_path:
                    downloaded.append((search_term, item, saved_path))
                    _report_material_downloaded(position, total, item, saved_path, on_downloaded)
        except aigei.AigeiError:
            if on_paid_failure is not None:
                on_paid_failure(downloaded)
            raise
        return downloaded

    workers = min(_get_material_concurrency(), total)
    if workers == 1:
        downloaded = []
        for position, (search_term, item) in enumerate(materials, start=1):
            try:
                headers = _item_request_headers(item)
                if headers is not None:
                    saved_video_path = save_video(
                        video_url=item.url,
                        save_dir=material_directory,
                        request_headers=headers,
                    )
                else:
                    saved_video_path = save_video(
                        video_url=item.url,
                        save_dir=material_directory,
                    )
            except Exception as exc:
                logger.error(
                    "failed to download material video: "
                    f"provider={item.provider}, "
                    f"error={type(exc).__name__}, "
                    f"detail={_redact_request_error(exc, item.url)}"
                )
                continue
            if saved_video_path:
                downloaded.append((search_term, item, saved_video_path))
                _report_material_downloaded(
                    position, total, item, saved_video_path, on_downloaded
                )
        return downloaded

    futures = {}
    with ThreadPoolExecutor(
        max_workers=workers,
        thread_name_prefix="material-download",
    ) as executor:
        for search_term, item in materials:
            headers = _item_request_headers(item)
            submit_args = (
                (item.url, material_directory, headers)
                if headers is not None
                else (item.url, material_directory)
            )
            futures[executor.submit(
                copy_context().run,
                logging_utils.bind_log_scope(save_video),
                *submit_args,
            )] = (search_term, item)

        downloaded = []
        for position, future in enumerate(futures, start=1):
            search_term, item = futures[future]
            try:
                saved_video_path = future.result()
            except Exception as exc:
                logger.error(
                    "failed to download material video: "
                    f"provider={item.provider}, "
                    f"error={type(exc).__name__}, "
                    f"detail={_redact_request_error(exc, item.url)}"
                )
                continue
            if saved_video_path:
                downloaded.append((search_term, item, saved_video_path))
                _report_material_downloaded(
                    position, total, item, saved_video_path, on_downloaded
                )
        return downloaded


def _select_materials_until_duration(
    materials: List[tuple[str, MaterialInfo]],
    max_clip_duration: int,
    audio_duration: float,
    current_duration: float = 0.0,
    clip_speed: float = 1.0,
    duration_reached: Callable[[float, float], bool] = operator.gt,
) -> List[tuple[str, MaterialInfo]]:
    """
    按候选顺序选取一轮素材，避免并发时下载已经超过配音时长的候选。

    返回 ``materials`` 的前缀子集：从第一个候选开始累加，累加时长首次
    超过配音时长时停止（含超出的那一个）。调用方据此前缀属性判断哪些
    候选在本轮被实际尝试。
    """
    selected = []
    total_duration = current_duration
    for material in materials:
        selected.append(material)
        total_duration += _first_clip_duration(
            material[1], max_clip_duration, clip_speed
        )
        if duration_reached(total_duration, audio_duration):
            break
    return selected


def _aigei_duration_reached(duration: float, required: float) -> bool:
    # 未提供目标时长时仍下载一条，用于单独获取素材。
    return duration > 0 and coverage_reached(duration, required)


def _persist_interrupted_material_batch(task_id, previous_sources, downloaded):
    # 感知扣费结果不确定时仍要结束任务，但已发布的文件需要保留可追溯的来源。
    sources = list(previous_sources)
    for _, item, path in downloaded:
        try:
            sources.append(_material_source_record(item, path))
        except Exception as exc:
            logger.warning(f"failed to record downloaded Aigei material: {type(exc).__name__}")
    if sources:
        _persist_material_sources(task_id, sources)


class _SidewaysAigeiPreview(Exception):
    """选中的免费预览确认横倒，应跳过正式取链。"""


def _save_aigei_material(
    item: MaterialInfo, directory: str, key: str, video_aspect: VideoAspect | None = None,
    orientation: video_orientation.SidewaysDetector | None = None,
) -> str:
    cache_identity = "aigei:" + utils.md5(key) + ":" + item.url
    directory = directory or utils.storage_dir("cache_videos")
    cache_hash = utils.md5(cache_identity.split("#", 1)[0])
    lock_index = int(cache_hash[:2], 16) % _AIGEI_DOWNLOAD_LOCK_COUNT
    lock_path = Path(directory) / f".aigei-{lock_index}.lock"
    request_id = ""
    requested_download = False

    def resolve_url():
        nonlocal request_id, requested_download
        if orientation is not None and orientation.is_sideways(aigei.preview_frames(item)):
            raise _SidewaysAigeiPreview
        url, request_id = aigei.download_url(item.url, key)
        requested_download = True
        return url

    try:
        # CLI、API 工作进程和 WebUI 共享目录。锁覆盖查缓存、付费取链和文件发布。
        with FileLock(lock_path, timeout=300):
            path = save_video(cache_identity, directory, resolve_url=resolve_url)
    except _SidewaysAigeiPreview:
        logger.info(f"skipping sideways Aigei preview: asset_id={(item.source_info or {}).get('asset_id')}")
        return ""
    except (OSError, ValueError, requests.RequestException, material_upload.MaterialServiceError):
        raise aigei.AigeiError("file_failed", request_id) from None
    if not path:
        raise aigei.AigeiError("file_failed", request_id)
    if video_aspect is not None:
        clip = None
        try:
            # 与合成使用同一个解码器，按应用旋转标记后的显示尺寸验证，旧缓存也要检查。
            clip = video._open_video_clip_quietly(path)
            width, height = clip.size
            aspect_matches = _matches_video_aspect(width, height, video_aspect)
            sideways = aspect_matches and orientation is not None and orientation.is_sideways_video(clip)
        except Exception:
            raise aigei.AigeiError("file_failed", request_id) from None
        finally:
            video.close_clip(clip)
        if not aspect_matches:
            logger.warning(
                f"skipping Aigei video with mismatched display aspect: "
                f"file={os.path.basename(path)}, size={width}x{height}, target={video_aspect}"
            )
            if requested_download:
                raise aigei.AigeiError("aspect_mismatch", request_id)
            return ""
        if sideways:
            logger.warning(f"skipping Aigei video with sideways content: file={os.path.basename(path)}")
            if requested_download:
                raise aigei.AigeiError("sideways_content", request_id)
            return ""
    return path


def download_videos(
    task_id: str,
    search_terms: List[str],
    source: str = "pexels",
    video_aspect: VideoAspect = VideoAspect.portrait,
    video_concat_mode: VideoConcatMode = VideoConcatMode.random,
    audio_duration: float = 0.0,
    max_clip_duration: int = 5,
    clip_speed: float = 1.0,
    match_script_order: bool = False,
    progress_callback: Callable[[float], None] | None = None,
    image_motion: ImageMotion = ImageMotion.zoom,
    jalapeno_video_endpoint: volcengine_seedance.SeedanceEndpoint | None = None,
    codex_image_context=None,
    hiapi_video_settings: hiapi_video.VideoSettings | None = None,
) -> List[str]:
    """
    搜索并下载覆盖配音时长所需的素材，返回本地文件路径。

    ``progress_callback`` 可选：库存素材每下完一个
    文件就以 0~1 的完成比例调用一次，供任务层推进进度条。按需生成的付费
    素材源不报告下载进度。

    ``clip_speed`` is the speed at which combine_videos() plays the clips. The
    stock sources count each video by the seconds its first clip fills at that
    speed.
    """
    if not isinstance(source, str) or source not in MATERIAL_DOWNLOAD_SOURCES:
        raise ValueError(f"unsupported material download source: {source!r}")

    # 库存和按需付费素材统一使用与合成阶段相同的实际播放速度。
    clip_speed = utils.normalize_clip_speed(clip_speed)

    # Resolve the stock entry only for stock sources. Unknown sources must
    # never inherit Pexels credentials or silently search a different service.
    stock_searchers = {
        "pexels": pexels.search_videos_pexels,
        "pixabay": pixabay.search_videos_pixabay,
        "coverr": coverr.search_videos_coverr,
        "wikimedia": search_videos_wikimedia,
    }
    remote_search_videos = stock_searchers.get(source)
    save_paid_material = None
    duration_reached = operator.gt
    if source == "aigei":
        key = aigei.api_key()
        if not key:
            raise aigei.AigeiError("key_required")
        remote_search_videos = partial(aigei.search_videos, key=key)
        orientation = video_orientation.load_detector() if video_aspect == VideoAspect.portrait else None
        save_paid_material = partial(
            _save_aigei_material, key=key, video_aspect=video_aspect, orientation=orientation,
        )
        duration_reached = _aigei_duration_reached

    def search_videos(
        search_term: str,
        minimum_duration: int,
        video_aspect: VideoAspect,
    ) -> List[MaterialInfo]:
        if source == "aigei":
            # 文件 ID 和报价依赖当前账号，跳过以公开直链为键的库存搜索缓存。
            return remote_search_videos(search_term, minimum_duration, video_aspect)
        return _search_videos_with_cache(
            provider=source,
            search_videos=remote_search_videos,
            search_term=search_term,
            minimum_duration=minimum_duration,
            video_aspect=video_aspect,
        )

    material_directory = config.app.get("material_directory", "").strip()
    if material_directory == "task":
        material_directory = utils.task_dir(task_id)
    elif material_directory and not os.path.isdir(material_directory):
        material_directory = ""

    if source == "infistar":
        return _download_paid_content_on_demand(
            task_id=task_id, search_terms=search_terms, video_aspect=video_aspect,
            audio_duration=audio_duration, max_clip_duration=max_clip_duration,
            generate_video=infistar_video.generate_video,
            error_type=infistar_video.InfistarVideoError, label="Infistar",
            clip_speed=clip_speed,
        )
    if source == "hiapi":
        settings = hiapi_video_settings or hiapi_video.video_settings()
        # 本地可发现的参数错误要在第一段付费提交之前处理。
        prompts = [hiapi_video.prepare_prompt(settings.model, term) for term in search_terms]
        return _download_paid_content_on_demand(
            task_id=task_id, search_terms=prompts, video_aspect=video_aspect,
            audio_duration=audio_duration, max_clip_duration=max_clip_duration,
            generate_video=partial(hiapi_video.generate_video, settings=settings),
            error_type=hiapi_video.HiAPIVideoError, label="HiAPI",
            clip_speed=clip_speed,
        )
    if source == "modelflare":
        return _download_paid_content_on_demand(
            task_id=task_id, search_terms=search_terms, video_aspect=video_aspect,
            audio_duration=audio_duration, max_clip_duration=max_clip_duration,
            generate_video=partial(modelflare_video.generate_video, settings=modelflare_video.video_settings()),
            error_type=modelflare_video.ModelflareVideoError, label="Modelflare",
            clip_speed=clip_speed,
        )
    if source == "yir":
        # 本地可发现的提示词错误要在第一段付费提交之前处理。
        prompts = [yir_video.prepare_prompt(term) for term in search_terms]
        return _download_paid_content_on_demand(
            task_id=task_id, search_terms=prompts, video_aspect=video_aspect,
            audio_duration=audio_duration, max_clip_duration=max_clip_duration,
            generate_video=partial(yir_video.generate_video, settings=yir_video.video_settings()),
            error_type=yir_video.YirVideoError, label="Yir",
            clip_speed=clip_speed,
        )
    if source == "pixelrouter":
        # 本地可发现的提示词错误要在第一段付费提交之前处理。
        prompts = [pixelrouter_video.prepare_prompt(term) for term in search_terms]
        return _download_paid_content_on_demand(
            task_id=task_id, search_terms=prompts, video_aspect=video_aspect,
            audio_duration=audio_duration, max_clip_duration=max_clip_duration,
            generate_video=partial(pixelrouter_video.generate_video, settings=pixelrouter_video.video_settings()),
            error_type=pixelrouter_video.PixelRouterVideoError, label="Pixel Router",
            clip_speed=clip_speed,
        )
    if source == "imagineart":
        # 本地可发现的提示词错误要在第一段付费提交之前处理。
        prompts = [imagineart_video.prepare_prompt(term) for term in search_terms]
        return _download_paid_content_on_demand(
            task_id=task_id, search_terms=prompts, video_aspect=video_aspect,
            audio_duration=audio_duration, max_clip_duration=max_clip_duration,
            generate_video=partial(
                imagineart_video.generate_video, settings=imagineart_video.video_settings()
            ),
            error_type=imagineart_video.ImagineArtVideoError, label="ImagineArt",
            clip_speed=clip_speed,
        )
    # These generators already share exactly the same task-level contract.
    # Keep their distinct submission/poll/download implementations intact.
    on_demand = {
        "wavespeed": _download_videos_wavespeed_on_demand,
        "ofox": _download_videos_ofox_on_demand,
        "muapi": _download_videos_muapi_on_demand,
        "useapi": _download_videos_useapi_on_demand,
        "metaso_minimax": _download_videos_metaso_minimax_on_demand,
    }
    if source in on_demand:
        return on_demand[source](
            task_id=task_id,
            search_terms=search_terms,
            video_aspect=video_aspect,
            audio_duration=audio_duration,
            max_clip_duration=max_clip_duration,
            clip_speed=clip_speed,
            material_directory=material_directory,
        )
    if source in {"volcengine_seedance", "jalapeno"}:
        # 与 WaveSpeed 相同，方舟官方接口会创建异步付费任务。必须按需逐段
        # 生成，只购买当前配音时长真正需要的素材。
        return _download_videos_seedance_on_demand(
            task_id=task_id,
            search_terms=search_terms,
            video_aspect=video_aspect,
            audio_duration=audio_duration,
            max_clip_duration=max_clip_duration,
            clip_speed=clip_speed,
            material_directory=material_directory,
            source=source,
            endpoint_snapshot=jalapeno_video_endpoint,
        )
    if source in {"openai_image", "codex_image", "useapi_image"}:
        # 与 WaveSpeed 相同的按需付费语义：文生图按张计费，逐段生成、凑够
        # 所需时长立即停止。生成结果是一次性的本地图片文件，也不参与 24
        # 小时搜索缓存——缓存会让不同任务反复拿到同一张图。
        image_options = {}
        if source == "codex_image":
            image_options = {
                "image_generator": image.generate_images_codex,
                "provider": source,
                "codex_image_context": codex_image_context,
            }
        elif source == "useapi_image":
            image_options = {
                "image_generator": image.generate_images_useapi,
                "provider": source,
            }
        return _download_videos_openai_image_on_demand(
            task_id=task_id,
            search_terms=search_terms,
            video_aspect=video_aspect,
            audio_duration=audio_duration,
            max_clip_duration=max_clip_duration,
            clip_speed=clip_speed,
            material_directory=material_directory,
            image_motion=image_motion,
            **image_options,
        )

    if remote_search_videos is None:
        raise ValueError(f"no material downloader registered for source: {source!r}")

    if match_script_order:
        script_order_kwargs: dict[str, Any] = {
            "task_id": task_id,
            "search_terms": search_terms,
            "search_videos": search_videos,
            "video_aspect": video_aspect,
            "audio_duration": audio_duration,
            "max_clip_duration": max_clip_duration,
            "clip_speed": clip_speed,
            "material_directory": material_directory,
            "progress_callback": progress_callback,
            "save_paid_material": save_paid_material,
        }
        if source == "wikimedia":
            script_order_kwargs["fill_wikimedia_images"] = True
            script_order_kwargs["image_motion"] = image_motion
        return _download_videos_by_script_order(**script_order_kwargs)

    valid_video_items = []
    valid_video_urls = []
    found_duration = 0.0
    for search_term, video_items in _search_terms_in_parallel(
        search_terms=search_terms,
        search_videos=search_videos,
        minimum_duration=max_clip_duration,
        video_aspect=video_aspect,
    ):
        for item in video_items:
            if item.url not in valid_video_urls:
                valid_video_items.append(item)
                valid_video_urls.append(item.url)
                found_duration += item.duration

    logger.info(
        f"found total videos: {len(valid_video_items)}, required duration: {audio_duration} seconds, found duration: {found_duration} seconds"
    )
    video_paths = []
    material_sources: list[dict[str, Any]] = []
    on_paid_failure = partial(_persist_interrupted_material_batch, task_id, material_sources)

    concat_mode_value = getattr(video_concat_mode, "value", video_concat_mode)
    if concat_mode_value == VideoConcatMode.random.value:
        random.shuffle(valid_video_items)

    total_duration = 0.0
    on_downloaded = _covered_duration_reporter(
        progress_callback, audio_duration, max_clip_duration, clip_speed
    )
    pending_items = list(valid_video_items)
    # 默认/随机路径同样受素材并发配置控制：按串行逻辑的停止条件预选每轮
    # 候选（顺序累加、首次超过配音时长即停）。全部下载成功时，每轮下载集合
    # 与串行逻辑完全一致；下载失败的候选在下一轮用后续候选补足。
    while pending_items and not duration_reached(total_duration, audio_duration):
        batch = []
        projected_duration = total_duration
        for item in pending_items:
            batch.append(item)
            projected_duration += _first_clip_duration(
                item, max_clip_duration, clip_speed
            )
            if duration_reached(projected_duration, audio_duration):
                break
        for item in batch:
            source_info = item.source_info if isinstance(item.source_info, dict) else {}
            logger.info(
                f"downloading {item.provider} video: "
                f"asset_id={source_info.get('asset_id') or 'unknown'}"
            )
        downloaded_materials = _download_materials_in_parallel(
            materials=[("", item) for item in batch],
            material_directory=material_directory,
            on_downloaded=on_downloaded,
            save_paid_material=save_paid_material,
            on_paid_failure=on_paid_failure,
        )
        pending_items = pending_items[len(batch):]
        for _, item, saved_video_path in downloaded_materials:
            try:
                if saved_video_path:
                    logger.info(f"video saved: {saved_video_path}")
                    video_paths.append(saved_video_path)
                    try:
                        material_sources.append(
                            _material_source_record(item, saved_video_path)
                        )
                    except Exception as source_error:
                        # 来源记录异常不能把已经成功下载的素材视为下载失败，更不能
                        # 阻断视频生成；保留供应商和异常类型用于后续定位。
                        logger.warning(
                            "failed to prepare material source record: "
                            f"provider={item.provider}, "
                            f"error={type(source_error).__name__}, detail={source_error}"
                        )
                    seconds = _first_clip_duration(item, max_clip_duration, clip_speed)
                    total_duration += seconds
                    if duration_reached(total_duration, audio_duration):
                        logger.info(
                            f"total duration of downloaded videos: {round(total_duration, 2)} seconds, skip downloading more"
                        )
                        break
            except Exception as e:
                logger.error(
                    "failed to download material video: "
                    f"provider={item.provider}, error={type(e).__name__}, "
                    f"detail={_redact_request_error(e, item.url)}"
                )
    if source == "wikimedia" and not duration_reached(total_duration, audio_duration):
        total_duration = _fill_wikimedia_images(
            search_terms=search_terms,
            video_aspect=video_aspect,
            audio_duration=audio_duration,
            max_clip_duration=max_clip_duration,
            clip_speed=clip_speed,
            material_directory=material_directory,
            task_id=task_id,
            image_motion=image_motion,
            match_script_order=False,
            video_paths=video_paths,
            material_sources=material_sources,
            total_duration=total_duration,
            on_downloaded=on_downloaded,
        )
    logger.success(f"downloaded {len(video_paths)} videos")
    _persist_material_sources(task_id, material_sources)
    if save_paid_material is not None and not video_paths:
        raise aigei.AigeiError("no_matches")
    return video_paths


def _download_videos_wavespeed_on_demand(
    *,
    task_id: str,
    search_terms: List[str],
    video_aspect: VideoAspect,
    audio_duration: float,
    max_clip_duration: int,
    material_directory: str,
    clip_speed: float = 1.0,
) -> List[str]:
    """
    按脚本片段顺序逐段生成 WaveSpeed 素材，凑够所需总时长立即停止。

    每个关键词天然对应一个脚本片段，生成即付费：先全量生成再挑选会为
    用不到的片段付费。这里每生成一段就立刻下载并累计有效时长（与库存
    流程一致，按片段时长封顶），累计覆盖所需配音时长后不再触发新的生成
    请求。远端明确失败的片段可跳过；状态不明或下载失败的付费任务必须
    保留 ID 并终止本地任务。
    """
    video_paths: List[str] = []
    material_sources: list[dict[str, Any]] = []

    try:
        required_duration = float(audio_duration)
    except (TypeError, ValueError, OverflowError) as exc:
        raise ValueError("WaveSpeed audio duration must be finite") from exc
    if not math.isfinite(required_duration):
        raise ValueError("WaveSpeed audio duration must be finite")
    if required_duration <= 0:
        logger.warning(
            "skip WaveSpeed paid generation because required audio duration "
            f"is not positive: duration={required_duration}"
        )
        _persist_material_sources(task_id, material_sources)
        return video_paths

    try:
        clip_duration = int(max_clip_duration)
    except (TypeError, ValueError, OverflowError) as exc:
        raise ValueError("WaveSpeed clip duration must be a positive integer") from exc
    if clip_duration <= 0:
        raise ValueError("WaveSpeed clip duration must be a positive integer")

    total_duration = 0.0
    for search_term in search_terms:
        try:
            video_items = wavespeed.generate_videos_wavespeed(
                search_term=search_term,
                minimum_duration=clip_duration,
                video_aspect=video_aspect,
            )
        except (wavespeed.WaveSpeedUnconfirmedTaskError, wavespeed.WaveSpeedDownloadError) as e:
            # 已提交的付费任务状态不明或已完成但产物不可用，必须停止后续下单。
            # 远端可能已经计费，因此就地停止，
            # 把 prediction id 交给任务层写入失败状态，供用户找回产物。
            logger.error(
                "stop submitting new wavespeed tasks, the last submitted task "
                f"requires recovery: prediction_id={e.prediction_id or 'unknown'}, "
                f"detail={e}"
            )
            _persist_material_sources(task_id, material_sources)
            raise
        for item in video_items:
            saved_video_path = _save_generated_video_with_retry(
                item.url, material_directory, "wavespeed"
            )
            if not saved_video_path:
                source_info = (
                    item.source_info if isinstance(item.source_info, dict) else {}
                )
                prediction_id = str(source_info.get("asset_id") or "").strip()
                _persist_material_sources(task_id, material_sources)
                raise wavespeed.WaveSpeedDownloadError(
                    "WaveSpeed generated a paid video but the result could not be "
                    f"downloaded: id={prediction_id or 'unknown'}",
                    prediction_id=prediction_id,
                )
            logger.info(f"video saved: {saved_video_path}")
            video_paths.append(saved_video_path)
            try:
                material_sources.append(_material_source_record(item, saved_video_path))
            except Exception as source_error:
                # 与库存源一致：来源记录异常不能把已经付费生成并成功下载的
                # 素材当作失败，更不能阻断视频生成。
                logger.warning(
                    "failed to prepare material source record: "
                    f"provider={item.provider}, "
                    f"error={type(source_error).__name__}, detail={source_error}"
                )
            total_duration += _first_clip_duration(item, clip_duration, clip_speed)
            if coverage_reached(total_duration, required_duration):
                break
        if coverage_reached(total_duration, required_duration):
            logger.info(
                "generated materials cover the required duration, stop "
                f"generating more clips: generated={total_duration:.1f}s, "
                f"required={required_duration:.1f}s"
            )
            break
    logger.success(f"generated and downloaded {len(video_paths)} videos")
    _persist_material_sources(task_id, material_sources)
    return video_paths


def _download_videos_seedance_on_demand(
    *,
    task_id: str,
    search_terms: List[str],
    video_aspect: VideoAspect,
    audio_duration: float,
    max_clip_duration: int,
    material_directory: str,
    clip_speed: float = 1.0,
    source: str = "volcengine_seedance",
    endpoint_snapshot: volcengine_seedance.SeedanceEndpoint | None = None,
) -> List[str]:
    """顺序生成 Seedance 素材，覆盖配音时长后立即停止付费下单。"""
    service = jalapeno_video if source == "jalapeno" else volcengine_seedance
    generation_options = (
        {"endpoint_snapshot": endpoint_snapshot}
        if source == "jalapeno" and endpoint_snapshot is not None else {}
    )
    video_paths: List[str] = []
    material_sources: list[dict[str, Any]] = []

    # 付费生成循环必须先验证控制循环次数的两个时长。NaN/Infinity 会让
    # ``total_duration >= audio_duration`` 永远不成立，而非正片段时长会让
    # 累计值无法增长，两者都可能为全部关键词创建无用的付费任务。
    try:
        required_duration = float(audio_duration)
    except (TypeError, ValueError) as exc:
        raise volcengine_seedance.VolcEngineSeedanceError(
            "Seedance audio duration must be a finite number"
        ) from exc
    if not math.isfinite(required_duration):
        raise volcengine_seedance.VolcEngineSeedanceError(
            "Seedance audio duration must be a finite number"
        )
    if required_duration <= 0:
        logger.warning(
            "skip Seedance paid generation because required audio duration is "
            f"not positive: duration={required_duration}"
        )
        _persist_material_sources(task_id, material_sources)
        return video_paths

    try:
        clip_duration = int(max_clip_duration)
    except (TypeError, ValueError, OverflowError) as exc:
        raise volcengine_seedance.VolcEngineSeedanceError(
            "Seedance clip duration must be a positive integer"
        ) from exc
    if clip_duration <= 0:
        raise volcengine_seedance.VolcEngineSeedanceError(
            "Seedance clip duration must be a positive integer"
        )

    total_duration = 0.0
    for search_term in search_terms:
        try:
            video_items = service.generate_videos(
                search_term=search_term,
                minimum_duration=clip_duration,
                video_aspect=video_aspect,
                **generation_options,
            )
        except volcengine_seedance.VolcEngineSeedanceUnconfirmedTaskError as exc:
            # 远端付费任务仍可能成功。立即停止继续下单，并保留任务 ID，方便
            # 用户随后在方舟控制台确认或找回结果。
            logger.error(
                "stop submitting new Seedance tasks because the last paid task "
                f"is unconfirmed: task_id={exc.task_id or 'unknown'}, detail={exc}"
            )
            _persist_material_sources(task_id, material_sources)
            raise
        except volcengine_seedance.VolcEngineSeedanceError as exc:
            logger.error(f"Seedance generation failed before completion: {exc}")
            _persist_material_sources(task_id, material_sources)
            raise

        for item in video_items:
            saved_video_path = _save_generated_video_with_retry(
                item.url, material_directory, source
            )
            if not saved_video_path:
                # 远端任务已完成并产生费用，本地下载失败时必须把远端任务 ID
                # 带回任务状态，便于用户去方舟控制台找回结果。这里直接抛出
                # 专用错误，同时阻止后续关键词继续创建新的付费任务。
                source_info = (
                    item.source_info if isinstance(item.source_info, dict) else {}
                )
                remote_task_id = str(source_info.get("asset_id") or "").strip()
                _persist_material_sources(task_id, material_sources)
                raise volcengine_seedance.VolcEngineSeedanceDownloadError(
                    "Seedance generated a paid video but the result could not be "
                    f"downloaded: id={remote_task_id or 'unknown'}",
                    task_id=remote_task_id,
                )
            logger.info(f"video saved: {saved_video_path}")
            if source == "jalapeno":
                # 同为 480p，不同网关实际可能返回 854 或 864 宽。按下载成片
                # 测量尺寸与时长，保证来源记录准确，避免高估素材覆盖范围。
                try:
                    with VideoFileClip(saved_video_path) as downloaded:
                        actual_duration = float(downloaded.duration)
                        width, height = downloaded.size
                    if not math.isfinite(actual_duration) or actual_duration <= 0:
                        raise ValueError("invalid generated video duration")
                except Exception as exc:
                    remote_task_id = str((item.source_info or {}).get("asset_id") or "")
                    _persist_material_sources(task_id, material_sources)
                    raise volcengine_seedance.VolcEngineSeedanceDownloadError(
                        "Jalapeno Cloud generated a paid video but its local media could not be read",
                        task_id=remote_task_id,
                    ) from exc
                item.duration = actual_duration
                item.source_info = dict(item.source_info or {})
                item.source_info["rendition"] = {
                    **item.source_info.get("rendition", {}),
                    "width": width, "height": height,
                }
            video_paths.append(saved_video_path)
            try:
                material_sources.append(_material_source_record(item, saved_video_path))
            except Exception as source_error:
                logger.warning(
                    "failed to prepare generated material source record: "
                    f"provider={source}, "
                    f"error={type(source_error).__name__}, detail={source_error}"
                )
            total_duration += _first_clip_duration(item, clip_duration, clip_speed)
            if coverage_reached(total_duration, required_duration):
                break
        if coverage_reached(total_duration, required_duration):
            logger.info(
                "generated Seedance materials cover the required duration; stop "
                f"submitting paid tasks: generated={total_duration:.1f}s, "
                f"required={required_duration:.1f}s"
            )
            break

    logger.success(
        f"generated and downloaded {len(video_paths)} {source} videos"
    )
    _persist_material_sources(task_id, material_sources)
    return video_paths


def _download_videos_ofox_on_demand(
    *,
    task_id: str,
    search_terms: List[str],
    video_aspect: VideoAspect,
    audio_duration: float,
    max_clip_duration: int,
    material_directory: str,
    clip_speed: float = 1.0,
) -> List[str]:
    """顺序生成 OFox 素材，覆盖配音时长后立即停止付费下单。"""
    video_paths: List[str] = []
    material_sources: list[dict[str, Any]] = []

    # 付费生成循环必须先验证控制循环次数的两个时长。NaN/Infinity 会让
    # ``total_duration >= audio_duration`` 永远不成立，而非正片段时长会让
    # 累计值无法增长，两者都可能为全部关键词创建无用的付费任务。
    try:
        required_duration = float(audio_duration)
    except (TypeError, ValueError) as exc:
        raise ofox.OFoxError("OFox audio duration must be a finite number") from exc
    if not math.isfinite(required_duration):
        raise ofox.OFoxError("OFox audio duration must be a finite number")
    if required_duration <= 0:
        logger.warning(
            "skip OFox paid generation because required audio duration is "
            f"not positive: duration={required_duration}"
        )
        _persist_material_sources(task_id, material_sources)
        return video_paths

    try:
        clip_duration = int(max_clip_duration)
    except (TypeError, ValueError, OverflowError) as exc:
        raise ofox.OFoxError("OFox clip duration must be a positive integer") from exc
    if clip_duration <= 0:
        raise ofox.OFoxError("OFox clip duration must be a positive integer")

    total_duration = 0.0
    for search_term in search_terms:
        try:
            video_items = ofox.generate_videos(
                search_term=search_term,
                minimum_duration=clip_duration,
                video_aspect=video_aspect,
            )
        except ofox.OFoxUnconfirmedTaskError as exc:
            # 远端付费任务仍可能成功。立即停止继续下单，并保留任务 ID，方便
            # 用户随后在 OFox 控制台确认或找回结果。
            logger.error(
                "stop submitting new OFox tasks because the last paid task "
                f"is unconfirmed: task_id={exc.task_id or 'unknown'}, detail={exc}"
            )
            _persist_material_sources(task_id, material_sources)
            raise
        except ofox.OFoxError as exc:
            logger.error(f"OFox generation failed before completion: {exc}")
            _persist_material_sources(task_id, material_sources)
            raise

        # 单个关键词被远端明确判失败（如触发内容审核）时返回空列表：任务已
        # 结束、无计费悬念，跳过该片段继续生成后续关键词。
        for item in video_items:
            saved_video_path = _save_generated_video_with_retry(
                item.url, material_directory, "ofox"
            )
            if not saved_video_path:
                # 远端任务已完成并产生费用，本地下载失败时必须把远端任务 ID
                # 带回任务状态，便于用户去 OFox 控制台找回结果。这里直接抛出
                # 专用错误，同时阻止后续关键词继续创建新的付费任务。
                source_info = (
                    item.source_info if isinstance(item.source_info, dict) else {}
                )
                remote_task_id = str(source_info.get("asset_id") or "").strip()
                _persist_material_sources(task_id, material_sources)
                raise ofox.OFoxDownloadError(
                    "OFox generated a paid video but the result could not be "
                    f"downloaded: id={remote_task_id or 'unknown'}",
                    task_id=remote_task_id,
                )
            logger.info(f"video saved: {saved_video_path}")
            video_paths.append(saved_video_path)
            try:
                material_sources.append(_material_source_record(item, saved_video_path))
            except Exception as source_error:
                logger.warning(
                    "failed to prepare generated material source record: "
                    f"provider=ofox, "
                    f"error={type(source_error).__name__}, detail={source_error}"
                )
            total_duration += _first_clip_duration(item, clip_duration, clip_speed)
            if coverage_reached(total_duration, required_duration):
                break
        if coverage_reached(total_duration, required_duration):
            logger.info(
                "generated OFox materials cover the required duration; stop "
                f"submitting paid tasks: generated={total_duration:.1f}s, "
                f"required={required_duration:.1f}s"
            )
            break

    logger.success(f"generated and downloaded {len(video_paths)} OFox videos")
    _persist_material_sources(task_id, material_sources)
    return video_paths


def _download_videos_muapi_on_demand(
    *,
    task_id: str,
    search_terms: List[str],
    video_aspect: VideoAspect,
    audio_duration: float,
    max_clip_duration: int,
    material_directory: str,
    clip_speed: float = 1.0,
) -> List[str]:
    """Generate MuAPI materials until the narration duration is covered."""
    video_paths: List[str] = []
    material_sources: list[dict[str, Any]] = []

    try:
        required_duration = float(audio_duration)
    except (TypeError, ValueError) as exc:
        raise muapi.MuAPIError(
            "MuAPI audio duration must be a finite number"
        ) from exc
    if not math.isfinite(required_duration):
        raise muapi.MuAPIError("MuAPI audio duration must be a finite number")
    if required_duration <= 0:
        logger.warning(
            "skip MuAPI paid generation because required audio duration is "
            f"not positive: duration={required_duration}"
        )
        _persist_material_sources(task_id, material_sources)
        return video_paths

    try:
        clip_duration = int(max_clip_duration)
    except (TypeError, ValueError, OverflowError) as exc:
        raise muapi.MuAPIError(
            "MuAPI clip duration must be a positive integer"
        ) from exc
    if clip_duration <= 0:
        raise muapi.MuAPIError("MuAPI clip duration must be a positive integer")

    total_duration = 0.0
    for search_term in search_terms:
        try:
            video_items = muapi.generate_videos(
                search_term=search_term,
                minimum_duration=clip_duration,
                video_aspect=video_aspect,
            )
        except muapi.MuAPIUnconfirmedTaskError as exc:
            # An ambiguous paid submission must stop the loop: retrying with the
            # next keyword could create a duplicate charge.  The task ID is kept
            # for task-service recovery when the provider returned one.
            logger.error(
                "stop submitting new MuAPI tasks because the last paid task "
                f"is unconfirmed: task_id={exc.task_id or 'unknown'}, "
                f"detail={exc}"
            )
            _persist_material_sources(task_id, material_sources)
            raise
        except muapi.MuAPIError as exc:
            logger.error(f"MuAPI generation failed before completion: {exc}")
            _persist_material_sources(task_id, material_sources)
            raise

        for item in video_items:
            saved_video_path = _save_generated_video_with_retry(
                item.url, material_directory, "muapi"
            )
            if not saved_video_path:
                # The remote job completed and may already have incurred a
                # charge.  Do not submit a replacement task after download
                # failure; return the remote ID for manual recovery instead.
                source_info = (
                    item.source_info if isinstance(item.source_info, dict) else {}
                )
                remote_task_id = str(source_info.get("asset_id") or "").strip()
                _persist_material_sources(task_id, material_sources)
                raise muapi.MuAPIDownloadError(
                    "MuAPI generated a paid video but the result could not be "
                    f"downloaded: id={remote_task_id or 'unknown'}",
                    task_id=remote_task_id,
                )
            logger.info(f"video saved: {saved_video_path}")
            video_paths.append(saved_video_path)
            try:
                material_sources.append(_material_source_record(item, saved_video_path))
            except Exception as source_error:
                logger.warning(
                    "failed to prepare generated material source record: "
                    f"provider=muapi, error={type(source_error).__name__}, "
                    f"detail={source_error}"
                )
            try:
                downloaded_duration = _get_downloaded_video_duration(saved_video_path)
            except Exception as duration_error:
                source_info = (
                    item.source_info if isinstance(item.source_info, dict) else {}
                )
                remote_task_id = str(source_info.get("asset_id") or "").strip()
                _persist_material_sources(task_id, material_sources)
                raise muapi.MuAPIDownloadError(
                    "MuAPI generated a paid video but its downloaded duration "
                    "could not be measured: "
                    f"id={remote_task_id or 'unknown'}",
                    task_id=remote_task_id,
                ) from duration_error
            total_duration += utils.clip_playback_duration(
                downloaded_duration, clip_duration, clip_speed,
            )
            if coverage_reached(total_duration, required_duration):
                break
        if coverage_reached(total_duration, required_duration):
            logger.info(
                "generated MuAPI materials cover the required duration; stop "
                f"submitting paid tasks: generated={total_duration:.1f}s, "
                f"required={required_duration:.1f}s"
            )
            break

    logger.success(f"generated and downloaded {len(video_paths)} MuAPI videos")
    _persist_material_sources(task_id, material_sources)
    return video_paths


def _download_videos_useapi_on_demand(
    *,
    task_id: str,
    search_terms: List[str],
    video_aspect: VideoAspect,
    audio_duration: float,
    max_clip_duration: int,
    material_directory: str,
    clip_speed: float = 1.0,
) -> List[str]:
    """Generate useapi.net materials until the narration duration is covered."""
    video_paths: List[str] = []
    material_sources: list[dict[str, Any]] = []

    try:
        required_duration = float(audio_duration)
    except (TypeError, ValueError) as exc:
        raise useapi.UseAPIError(
            "useapi.net audio duration must be a finite number"
        ) from exc
    if not math.isfinite(required_duration):
        raise useapi.UseAPIError("useapi.net audio duration must be a finite number")
    if required_duration <= 0:
        logger.warning(
            "skip useapi.net generation because required audio duration is "
            f"not positive: duration={required_duration}"
        )
        _persist_material_sources(task_id, material_sources)
        return video_paths

    try:
        clip_duration = int(max_clip_duration)
    except (TypeError, ValueError, OverflowError) as exc:
        raise useapi.UseAPIError(
            "useapi.net clip duration must be a positive integer"
        ) from exc
    if clip_duration <= 0:
        raise useapi.UseAPIError("useapi.net clip duration must be a positive integer")

    total_duration = 0.0
    for search_term in search_terms:
        try:
            video_items = useapi.generate_videos(
                search_term=search_term,
                minimum_duration=clip_duration,
                video_aspect=video_aspect,
            )
        except useapi.UseAPIUnconfirmedTaskError as exc:
            # The generation may already be running on the user's account.
            # Submitting the next keyword could spend credits twice, so stop and
            # keep the job ID for recovery when useapi.net returned one.
            logger.error(
                "stop submitting new useapi.net jobs because the last job is "
                f"unconfirmed: job_id={exc.task_id or 'unknown'}, detail={exc}"
            )
            _persist_material_sources(task_id, material_sources)
            raise
        except useapi.UseAPIError as exc:
            logger.error(f"useapi.net generation failed before completion: {exc}")
            _persist_material_sources(task_id, material_sources)
            raise

        for item in video_items:
            source_info = item.source_info if isinstance(item.source_info, dict) else {}
            remote_task_id = str(source_info.get("asset_id") or "").strip()
            fallback_urls = source_info.get("fallback_urls")
            saved_video_path = ""
            # Dreamina serves the same file from more than one CDN host; try the
            # alternates before giving up on a generation that already ran.
            for video_url in [item.url, *(
                fallback_urls if isinstance(fallback_urls, list) else []
            )]:
                headers = useapi.download_headers(video_url)
                extra = {"request_headers": headers} if headers else {}
                saved_video_path = _save_generated_video_with_retry(
                    video_url, material_directory, "useapi", **extra
                )
                if saved_video_path:
                    break
            if not saved_video_path:
                # The job completed on the user's account. Do not submit a
                # replacement after a download failure; report the job ID.
                _persist_material_sources(task_id, material_sources)
                raise useapi.UseAPIDownloadError(
                    "useapi.net generated a video but the result could not be "
                    f"downloaded: id={remote_task_id or 'unknown'}",
                    task_id=remote_task_id,
                )
            logger.info(f"video saved: {saved_video_path}")
            video_paths.append(saved_video_path)
            try:
                material_sources.append(_material_source_record(item, saved_video_path))
            except Exception as source_error:
                logger.warning(
                    "failed to prepare generated material source record: "
                    f"provider=useapi, error={type(source_error).__name__}, "
                    f"detail={source_error}"
                )
            try:
                downloaded_duration = _get_downloaded_video_duration(saved_video_path)
            except Exception as duration_error:
                _persist_material_sources(task_id, material_sources)
                raise useapi.UseAPIDownloadError(
                    "useapi.net generated a video but its downloaded duration "
                    f"could not be measured: id={remote_task_id or 'unknown'}",
                    task_id=remote_task_id,
                ) from duration_error
            total_duration += utils.clip_playback_duration(
                downloaded_duration, clip_duration, clip_speed,
            )
            if coverage_reached(total_duration, required_duration):
                break
        if coverage_reached(total_duration, required_duration):
            logger.info(
                "generated useapi.net materials cover the required duration; stop "
                f"submitting jobs: generated={total_duration:.1f}s, "
                f"required={required_duration:.1f}s"
            )
            break

    logger.success(f"generated and downloaded {len(video_paths)} useapi.net videos")
    _persist_material_sources(task_id, material_sources)
    return video_paths


def _download_videos_metaso_minimax_on_demand(
    *,
    task_id: str,
    search_terms: List[str],
    video_aspect: VideoAspect,
    audio_duration: float,
    max_clip_duration: int,
    material_directory: str,
    clip_speed: float = 1.0,
) -> List[str]:
    """顺序生成秘塔 MiniMax 素材，覆盖配音时长后立即停止付费下单。"""
    video_paths: List[str] = []
    material_sources: list[dict[str, Any]] = []

    # 远端最短生成 4 秒，但本地仍按用户片段时长裁剪和累计。提前验证循环
    # 控制参数，避免 NaN、Infinity 或非正数让停止条件永远无法满足，进而把
    # 所有关键词都提交为付费任务。
    try:
        required_duration = float(audio_duration)
    except (TypeError, ValueError) as exc:
        raise metaso_minimax.MetasoMiniMaxError(
            "Metaso MiniMax audio duration must be a finite number"
        ) from exc
    if not math.isfinite(required_duration):
        raise metaso_minimax.MetasoMiniMaxError(
            "Metaso MiniMax audio duration must be a finite number"
        )
    if required_duration <= 0:
        logger.warning(
            "skip Metaso MiniMax paid generation because required audio duration "
            f"is not positive: duration={required_duration}"
        )
        _persist_material_sources(task_id, material_sources)
        return video_paths

    try:
        clip_duration = int(max_clip_duration)
    except (TypeError, ValueError, OverflowError) as exc:
        raise metaso_minimax.MetasoMiniMaxError(
            "Metaso MiniMax clip duration must be a positive integer"
        ) from exc
    if clip_duration <= 0:
        raise metaso_minimax.MetasoMiniMaxError(
            "Metaso MiniMax clip duration must be a positive integer"
        )

    total_duration = 0.0
    for search_term in search_terms:
        try:
            video_items = metaso_minimax.generate_videos(
                search_term=search_term,
                minimum_duration=clip_duration,
                video_aspect=video_aspect,
            )
        except metaso_minimax.MetasoMiniMaxUnconfirmedTaskError as exc:
            # 请求或轮询状态不明时，远端任务仍可能成功并计费。立即停止整个
            # 生成循环，防止后续关键词继续下单，并把任务 ID 交给任务服务保存。
            logger.error(
                "stop submitting new Metaso MiniMax tasks because the last paid "
                f"task is unconfirmed: task_id={exc.task_id or 'unknown'}, "
                f"detail={exc}"
            )
            _persist_material_sources(task_id, material_sources)
            raise
        except metaso_minimax.MetasoMiniMaxError as exc:
            logger.error(f"Metaso MiniMax generation failed before completion: {exc}")
            _persist_material_sources(task_id, material_sources)
            raise

        for item in video_items:
            saved_video_path = _save_generated_video_with_retry(
                item.url, material_directory, "metaso_minimax"
            )
            if not saved_video_path:
                # 生成成功已产生费用，下载失败时不能继续创建新任务来替代。
                # 抛出携带远端 ID 的专用错误，供任务状态和人工恢复使用。
                source_info = (
                    item.source_info if isinstance(item.source_info, dict) else {}
                )
                remote_task_id = str(source_info.get("asset_id") or "").strip()
                _persist_material_sources(task_id, material_sources)
                raise metaso_minimax.MetasoMiniMaxDownloadError(
                    "Metaso MiniMax generated a paid video but the result could "
                    f"not be downloaded: id={remote_task_id or 'unknown'}",
                    task_id=remote_task_id,
                )
            logger.info(f"video saved: {saved_video_path}")
            video_paths.append(saved_video_path)
            try:
                material_sources.append(_material_source_record(item, saved_video_path))
            except Exception as source_error:
                logger.warning(
                    "failed to prepare generated material source record: "
                    f"provider=metaso_minimax, error={type(source_error).__name__}, "
                    f"detail={source_error}"
                )

            # 本地成片只使用用户选择的片段长度；即使 H3 因最短时长约束生成
            # 了更长素材，也不能把未使用部分计入覆盖时长并少生成必要画面。
            total_duration += _first_clip_duration(item, clip_duration, clip_speed)
            if coverage_reached(total_duration, required_duration):
                break
        if coverage_reached(total_duration, required_duration):
            logger.info(
                "generated Metaso MiniMax materials cover the required duration; "
                f"stop submitting paid tasks: generated={total_duration:.1f}s, "
                f"required={required_duration:.1f}s"
            )
            break

    logger.success(f"generated and downloaded {len(video_paths)} Metaso MiniMax videos")
    _persist_material_sources(task_id, material_sources)
    return video_paths


def _download_videos_by_script_order(
    task_id: str,
    search_terms: List[str],
    search_videos,
    video_aspect: VideoAspect,
    audio_duration: float,
    max_clip_duration: int,
    material_directory: str,
    progress_callback: Callable[[float], None] | None = None,
    clip_speed: float = 1.0,
    save_paid_material: Callable[[MaterialInfo, str], str] | None = None,
    fill_wikimedia_images: bool = False,
    image_motion: ImageMotion = ImageMotion.zoom,
) -> List[str]:
    """
    按脚本文案顺序下载素材。

    默认下载逻辑会把所有关键词的候选素材合并成一个大列表；如果第一个
    关键词返回很多结果，最终下载时可能一直消耗这个关键词的素材，后续
    脚本主题就排不上时间线。这里按关键词分组后轮询下载：
    第 1 轮取每个关键词的第 1 个候选，第 2 轮取每个关键词的第 2 个候选。
    这样在不重写视频合成引擎的前提下，尽量保证素材顺序贴近文案顺序。

    A download that fails is replaced by the next result of the same keyword in
    the same place. Left to the next round, the replacement would be appended
    after the last topic of the script.
    """
    logger.info("downloading videos with script-order material matching")
    candidate_groups = []
    valid_video_urls = set()
    found_duration = 0.0

    for search_term, video_items in _search_terms_in_parallel(
        search_terms=search_terms,
        search_videos=search_videos,
        minimum_duration=max_clip_duration,
        video_aspect=video_aspect,
    ):
        # A topic the script returns to gets the same search results again. Dedupe
        # only within one term, so the repeated term keeps its slot on the timeline;
        # candidates another term already took are skipped when a round is built.
        term_items = []
        term_urls = set()
        for item in video_items:
            if item.url in term_urls:
                continue
            term_items.append(item)
            term_urls.add(item.url)
            if item.url not in valid_video_urls:
                valid_video_urls.add(item.url)
                found_duration += item.duration

        if term_items:
            candidate_groups.append((search_term, term_items))

    logger.info(
        f"found total ordered video candidates: {sum(len(items) for _, items in candidate_groups)}, "
        f"required duration: {audio_duration} seconds, found duration: {found_duration} seconds"
    )

    video_paths = []
    material_sources: list[dict[str, Any]] = []
    # One round's files by keyword position, so a replacement keeps the place.
    saved_materials: dict[int, tuple[str, MaterialInfo, str]] = {}

    def on_paid_failure(downloaded: list[tuple[str, MaterialInfo, str]]) -> None:
        # Files bought earlier in the round are not in material_sources yet.
        _persist_interrupted_material_batch(
            task_id, material_sources, [*saved_materials.values(), *downloaded]
        )

    total_duration = 0.0
    on_downloaded = _covered_duration_reporter(
        progress_callback, audio_duration, max_clip_duration, clip_speed
    )
    # 每个关键词独立推进候选下标：只有本轮真正被选中下载的候选才推进，
    # 未被选中的候选保留到下一轮，避免被整轮统一的下标跳过。
    next_candidate_indices = [0] * len(candidate_groups)
    picked_urls = set()
    duration_reached = _aigei_duration_reached if save_paid_material else operator.gt

    def next_candidates(
        group_positions: Iterable[int],
    ) -> list[tuple[int, str, MaterialInfo]]:
        candidates = []
        round_urls = set()
        for group_position in group_positions:
            search_term, term_items = candidate_groups[group_position]
            # Skip candidates an earlier round or an earlier group of this round took.
            index = next_candidate_indices[group_position]
            while index < len(term_items) and (
                term_items[index].url in picked_urls
                or term_items[index].url in round_urls
            ):
                index += 1
            next_candidate_indices[group_position] = index
            if index < len(term_items):
                candidates.append((group_position, search_term, term_items[index]))
                round_urls.add(term_items[index].url)
        return candidates

    while candidate_groups and not duration_reached(total_duration, audio_duration):
        attempts = next_candidates(range(len(candidate_groups)))
        if not attempts:
            break

        saved_materials.clear()
        covered_duration = total_duration
        replacements_left = _SCRIPT_ORDER_MAX_REPLACEMENTS
        while attempts and not duration_reached(covered_duration, audio_duration):
            selected_materials = _select_materials_until_duration(
                materials=[(search_term, item) for _, search_term, item in attempts],
                max_clip_duration=max_clip_duration,
                audio_duration=audio_duration,
                current_duration=covered_duration,
                clip_speed=clip_speed,
                duration_reached=duration_reached,
            )
            # _select_materials_until_duration 返回候选列表的前缀子集，
            # 因此前 len(selected_materials) 个即本轮实际尝试下载的候选，
            # 只推进这些候选所在分组的下标。
            attempts = attempts[: len(selected_materials)]
            for group_position, _, item in attempts:
                next_candidate_indices[group_position] += 1
                picked_urls.add(item.url)

            downloaded_by_url = {
                downloaded[1].url: downloaded
                for downloaded in _download_materials_in_parallel(
                    materials=selected_materials,
                    material_directory=material_directory,
                    on_downloaded=on_downloaded,
                    save_paid_material=save_paid_material,
                    on_paid_failure=on_paid_failure,
                )
            }
            failed_positions = []
            for group_position, _, item in attempts:
                if item.url in downloaded_by_url:
                    saved_materials[group_position] = downloaded_by_url[item.url]
                    covered_duration += _first_clip_duration(
                        item, max_clip_duration, clip_speed
                    )
                else:
                    failed_positions.append(group_position)
            if not replacements_left:
                break
            replacements_left -= 1
            attempts = next_candidates(failed_positions)

        # 按关键词位置还原顺序，补下载的素材留在原关键词的位置上。
        for _, (search_term, item, saved_video_path) in sorted(saved_materials.items()):
            try:
                source_info = (
                    item.source_info if isinstance(item.source_info, dict) else {}
                )
                logger.info(
                    f"downloading ordered {item.provider} video for {search_term!r}: "
                    f"asset_id={source_info.get('asset_id') or 'unknown'}"
                )
                if saved_video_path:
                    logger.info(f"video saved: {saved_video_path}")
                    video_paths.append(saved_video_path)
                    try:
                        material_sources.append(
                            _material_source_record(item, saved_video_path)
                        )
                    except Exception as source_error:
                        logger.warning(
                            "failed to prepare ordered material source record: "
                            f"provider={item.provider}, "
                            f"error={type(source_error).__name__}, "
                            f"detail={source_error}"
                        )
                    total_duration += _first_clip_duration(
                        item, max_clip_duration, clip_speed
                    )
            except Exception as e:
                logger.error(
                    "failed to download ordered material video: "
                    f"provider={item.provider}, error={type(e).__name__}, "
                    f"detail={_redact_request_error(e, item.url)}"
                )
        if duration_reached(total_duration, audio_duration):
            logger.info(
                f"total duration of downloaded videos: {round(total_duration, 2)} seconds, skip downloading more"
            )

    terms_with_material = {
        str(rec.get("search_term") or "")
        for rec in material_sources
        if isinstance(rec, dict)
    }
    has_missing_term = any(term not in terms_with_material for term in search_terms)
    if fill_wikimedia_images and (
        has_missing_term or not duration_reached(total_duration, audio_duration)
    ):
        try:
            video_paths[:], material_sources[:], total_duration = _merge_wikimedia_images_by_script_order(
                search_terms=search_terms,
                video_aspect=video_aspect,
                audio_duration=audio_duration,
                max_clip_duration=max_clip_duration,
                clip_speed=clip_speed,
                material_directory=material_directory,
                task_id=task_id,
                image_motion=image_motion,
                video_paths=video_paths,
                material_sources=material_sources,
                on_downloaded=on_downloaded,
            )
        except Exception as e:
            logger.warning(
                "failed to fill ordered wikimedia image fallback: "
                f"error={type(e).__name__}, detail={_redact_request_error(e)}"
            )

    logger.success(f"downloaded {len(video_paths)} ordered videos")
    _persist_material_sources(task_id, material_sources)
    if save_paid_material is not None and not video_paths:
        raise aigei.AigeiError("no_matches")
    return video_paths


if __name__ == "__main__":
    download_videos(
        "test123", ["Money Exchange Medium"], audio_duration=100, source="pixabay"
    )


def _download_paid_content_on_demand(
    *, task_id, search_terms, video_aspect, audio_duration, max_clip_duration,
    generate_video, error_type, label, clip_speed=1.0,
):
    """逐段下单；素材够用即停止，未知状态或下载失败不继续购买下一段。"""
    try:
        required = float(audio_duration)
        clip_duration = int(max_clip_duration)
    except (ValueError, TypeError, OverflowError) as exc:
        raise error_type(f"{label} duration must be finite and positive") from exc
    if not math.isfinite(required) or clip_duration <= 0:
        raise error_type(f"{label} duration must be finite and positive")
    if required <= 0:
        _persist_material_sources(task_id, [])
        return []
    # 付费素材的覆盖时长必须和渲染阶段使用同一个有效播放速度。
    speed = utils.normalize_clip_speed(clip_speed)
    paths = []
    sources = []
    covered = 0.0
    try:
        for term in search_terms:
            if coverage_reached(covered, required):
                break
            item = generate_video(
                search_term=term, video_aspect=video_aspect,
                output_dir=utils.task_dir(task_id),
            )
            if not math.isfinite(item.duration) or item.duration <= 0:
                source = item.source_info if isinstance(item.source_info, dict) else {}
                raise error_type(
                    f"{label} generated media has invalid duration",
                    task_id=str(source.get("asset_id") or ""),
                )
            paths.append(item.url)
            sources.append(_material_source_record(item, item.url))
            covered += _first_clip_duration(item, clip_duration, speed)
    finally:
        _persist_material_sources(task_id, sources)
    return paths
