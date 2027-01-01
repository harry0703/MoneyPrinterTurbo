import itertools
import hashlib
from concurrent.futures import ThreadPoolExecutor
import io
import math
import os
import random
import re
import gc
import subprocess
import sys
import tempfile
import threading
import time
import unicodedata
from contextlib import ExitStack, contextmanager, redirect_stdout
from fractions import Fraction
from functools import lru_cache
from typing import Callable, List
from loguru import logger
import numpy as np
from moviepy import (
    AudioFileClip,
    CompositeAudioClip,
    CompositeVideoClip,
    ImageClip,
    TextClip,
    VideoClip,
    VideoFileClip,
    afx,
)
from moviepy.tools import cross_platform_popen_params, ffmpeg_escape_filename
from moviepy.video.io.ffmpeg_reader import FFMPEG_BINARY, FFMPEG_VideoReader
from moviepy.video.tools.subtitles import SubtitlesClip
from PIL import Image, ImageColor, ImageDraw, ImageFont, ImageOps

from app.config import config
from app.models import const
from app.models.schema import (
    ImageMotion,
    MaterialInfo,
    VideoAspect,
    VideoConcatMode,
    VideoFitMode,
    VideoParams,
    VideoTransitionMode,
)
from app.services import bgm as bgm_service
from app.services import voice
from app.services.utils import subtitle_shaping, video_effects
from app.utils import file_security, logging_utils, utils
from app.utils.subtitle_reader import moviepy_subtitles

class SubClippedVideoClip:
    def __init__(
        self,
        file_path,
        start_time=None,
        end_time=None,
        width=None,
        height=None,
        duration=None,
        source_file_path=None,
    ):
        self.file_path = file_path
        self.start_time = start_time
        self.end_time = end_time
        self.width = width
        self.height = height
        self.source_file_path = source_file_path or file_path
        if duration is None:
            self.duration = end_time - start_time
        else:
            self.duration = duration

    def __str__(self):
        return f"SubClippedVideoClip(file_path={self.file_path}, start_time={self.start_time}, end_time={self.end_time}, duration={self.duration}, width={self.width}, height={self.height})"


audio_codec = "aac"
# Docker 里的 ffmpeg/AAC 组合在默认配置下更容易出现音频质量波动，
# 这里显式抬高音频码率，避免成片阶段因为默认值过低而引入明显失真。
audio_bitrate = "192k"
fps = 30
# FFmpeg 按帧率拼接/转码时，最终时长可能比 MoviePy 读到的理论时长短几十毫秒。
# 这里给视频素材多留一个很小的安全余量，避免音频末尾因为帧舍入出现黑屏、
# 卡顿或最后一小段旁白没有画面的情况。
_VIDEO_DURATION_SAFETY_MARGIN = 0.1
_MIN_MATERIAL_DIMENSION = 480
# 消息类应用和部分编码器会把画面尺寸向下取整，例如 WhatsApp 会把 9:16 的
# 素材压成 478x850，比 480 少两个像素。直接按 480 硬卡会让这类素材全部被
# 丢弃，最终以 "no valid materials found" 整体失败。这里留一个很小的容差，
# 既能放行仅仅因为取整而略低于阈值的素材，也仍然能挡住真正的低清素材。
_MIN_DIMENSION_TOLERANCE = 10
# 默认串行处理片段，避免旧用户升级后 CPU 和内存占用突然增加。
# 需要加速时可自行提高并发数，但每路都会启动独立的编码任务。
_CLIP_PROCESSING_CONCURRENCY = 1


def _get_clip_processing_concurrency() -> int:
    try:
        concurrency = int(config.app.get("video_clip_concurrency", _CLIP_PROCESSING_CONCURRENCY))
    except (TypeError, ValueError):
        concurrency = _CLIP_PROCESSING_CONCURRENCY
    return max(1, min(8, concurrency))
_DEFAULT_VIDEO_CODEC = "libx264"
# ffmpeg 串联片段期间没有阶段日志，`subprocess.run` 又阻塞到进程退出，耗时拼接在
# 日志上表现为“无输出”。这里按间隔记录存活信息，便于区分编码中与已经卡死。
_FFMPEG_CONCAT_HEARTBEAT_SECONDS = 30.0
# MoviePy 写出最终成片时同样没有任何日志，一分钟的竖屏视频在 CPU 上要编码数
# 分钟。沿用拼接阶段的做法，按间隔记录存活信息。
_STAGE_HEARTBEAT_SECONDS = 30.0
_DEFAULT_FFMPEG_CONCAT_TIMEOUT_SECONDS = 3600
_SUBTITLE_SPRING_DURATION_SECONDS = 0.18
_MIN_SUBTITLE_SPRING_SCALE = 0.05
_MAX_SUBTITLE_SPRING_SCALE = 1.35
_SUPPORTED_VIDEO_CODECS = (
    "libx264",
    "h264_nvenc",
    "h264_amf",
    "h264_qsv",
    "h264_mf",
    "h264_videotoolbox",
)
_runtime_disabled_video_codecs = set()
# MoviePy pipes sRGB frames, and ffmpeg's default RGB→YUV matrix is BT.601 with no color tags,
# while players and YouTube decode untagged HD as BT.709 and shift the colors. Convert with the
# BT.709 matrix and tag the stream; setparams writes the tags the -color_* flags alone do not.
# The pixel format stays the encoder's choice: MoviePy leaves odd-sized frames to libx264.
_BT709_VIDEO_FILTER = (
    "scale=out_color_matrix=bt709:out_range=tv,"
    "setparams=color_primaries=bt709:color_trc=bt709:colorspace=bt709:range=tv"
)
_BT709_FFMPEG_PARAMS = ["-vf", _BT709_VIDEO_FILTER]


def _get_subtitle_spring_scale(time_seconds: float, duration_seconds: float) -> float:
    """返回字幕弹跳动画在指定时间点使用的缩放比例。"""
    if duration_seconds <= 0 or time_seconds >= duration_seconds:
        return 1.0

    progress = max(0.0, min(time_seconds / duration_seconds, 1.0))
    scale = 1.0 - math.exp(-6.0 * progress) * math.cos(2.5 * math.pi * progress)
    return max(
        _MIN_SUBTITLE_SPRING_SCALE,
        min(scale, _MAX_SUBTITLE_SPRING_SCALE),
    )


def _scale_subtitle_frame_on_canvas(frame: np.ndarray, scale: float) -> np.ndarray:
    """
    在保持画布尺寸不变的前提下，围绕中心缩放字幕画面或透明蒙版。

    MoviePy 将字幕颜色帧和透明蒙版分开保存。弹跳动画必须对二者使用完全
    相同的缩放与裁剪，否则动画首帧会把透明区域当成黑色文字轮廓合成到视频
    上。二维数组表示取值为 0～1 的蒙版，三维数组表示 RGB/RGBA 颜色帧。
    """
    if frame.ndim not in (2, 3):
        raise ValueError("subtitle frame must be a 2D mask or 3D color frame")

    height, width = frame.shape[:2]
    scaled_width = max(1, int(round(width * scale)))
    scaled_height = max(1, int(round(height * scale)))
    offset = ((width - scaled_width) // 2, (height - scaled_height) // 2)

    if frame.ndim == 2:
        # MoviePy 蒙版使用 0～1 浮点数，Pillow 的 L 模式使用 0～255；转换后
        # 再恢复原始类型和范围，确保 CompositeVideoClip 的透明度语义不变。
        mask_image = Image.fromarray(
            np.clip(frame * 255.0, 0, 255).astype(np.uint8)
        )
        resized_mask = mask_image.resize(
            (scaled_width, scaled_height),
            Image.Resampling.BILINEAR,
        )
        mask_canvas = Image.new("L", (width, height), 0)
        mask_canvas.paste(resized_mask, offset)
        return (np.asarray(mask_canvas) / 255.0).astype(frame.dtype, copy=False)

    if frame.shape[2] not in (3, 4):
        raise ValueError("subtitle color frame must use RGB or RGBA channels")
    color_image = Image.fromarray(frame)
    resized_color = color_image.resize(
        (scaled_width, scaled_height),
        Image.Resampling.BILINEAR,
    )
    background = (0, 0, 0, 0) if frame.shape[2] == 4 else (0, 0, 0)
    color_canvas = Image.new(color_image.mode, (width, height), background)
    color_canvas.paste(resized_color, offset)
    return np.asarray(color_canvas).astype(frame.dtype, copy=False)


def _apply_subtitle_spring_animation(clip, subtitle_duration: float):
    """同时缩放字幕颜色帧与蒙版，避免弹跳动画出现黑色首帧。"""
    animation_duration = min(
        _SUBTITLE_SPRING_DURATION_SECONDS,
        max(0.0, subtitle_duration),
    )
    if animation_duration <= 0:
        return clip

    def transform_frame(get_frame, time_seconds):
        frame = get_frame(time_seconds)
        scale = _get_subtitle_spring_scale(time_seconds, animation_duration)
        if scale == 1.0:
            return frame
        return _scale_subtitle_frame_on_canvas(frame, scale)

    # apply_to=["mask"] 是修复的关键：MoviePy 默认只处理颜色帧，旧实现因此
    # 在每条字幕出现时短暂保留原尺寸蒙版，并显示黑色文字轮廓。
    return clip.transform(transform_frame, apply_to=["mask"])


def _get_required_video_duration(audio_duration: float) -> float:
    """
    返回视频素材拼接的目标时长。

    使用场景：合成视频时需要素材时长覆盖旁白音频。只做到“刚好等于”
    音频时长时，FFmpeg 可能因为帧率舍入让最终视频略短，因此统一加一个
    轻量余量。函数独立出来，便于测试和后续按实际反馈调整余量大小。
    """
    return max(0.0, float(audio_duration) + _VIDEO_DURATION_SAFETY_MARGIN)


def is_material_resolution_acceptable(width: int, height: int) -> bool:
    """
    判断素材分辨率是否足够用于合成。

    标称最小值是 480x480，但允许比它低 `_MIN_DIMENSION_TOLERANCE` 个像素，
    以兼容编码器/消息应用向下取整导致的尺寸（例如 WhatsApp 的 478x850）。
    """
    min_dimension = _MIN_MATERIAL_DIMENSION - _MIN_DIMENSION_TOLERANCE
    return width >= min_dimension and height >= min_dimension


def _prioritize_unique_source_clips(
    subclipped_items: List[SubClippedVideoClip],
    concat_mode: VideoConcatMode,
    source_usage: dict[str, int] | None = None,
    source_groups: dict[str, str] | None = None,
) -> List[SubClippedVideoClip]:
    """
    优先让每个源素材只出现一次，降低成片里同一素材反复出现的概率。

    线上素材经常会遇到“一个长视频被切成多个短片段”的情况。旧逻辑在
    random 模式下直接打乱所有短片段，导致同一个源视频的多个切片可能
    分布在开头和中间，用户会感知为素材重复。本函数只调整片段顺序：
    先放每个源文件里最长的一个片段，剩余片段作为兜底；当素材总时长不足时，
    仍然允许后续片段补齐音频长度，避免破坏视频生成成功率。优先选择最长
    片段是为了避免随机选中视频尾部的零碎短片段，导致明明有足够素材却过早复用。
    """
    if not subclipped_items:
        return []

    concat_mode_value = getattr(concat_mode, "value", concat_mode)
    if concat_mode_value != VideoConcatMode.random.value:
        if source_usage is None:
            return subclipped_items
        if not source_groups:
            return sorted(
                subclipped_items,
                key=lambda item: source_usage.get(item.source_file_path, 0),
            )
        # Keep keyword rounds in order while rotating candidates within each keyword.
        groups = {}
        for item in subclipped_items:
            key = source_groups.get(item.source_file_path, item.source_file_path)
            groups.setdefault(key, []).append(item)
        for items in groups.values():
            items.sort(key=lambda item: source_usage.get(item.source_file_path, 0))
        return [
            item
            for row in itertools.zip_longest(*groups.values())
            for item in row
            if item is not None
        ]

    grouped_items: dict[str, list[SubClippedVideoClip]] = {}
    for item in subclipped_items:
        grouped_items.setdefault(item.source_file_path, []).append(item)

    primary_items = []
    overflow_items = []
    for items in grouped_items.values():
        primary_item = max(items, key=lambda item: item.duration)
        primary_items.append(primary_item)
        overflow_items.extend(item for item in items if item is not primary_item)

    random.shuffle(primary_items)
    random.shuffle(overflow_items)
    if source_usage is not None:
        # Stable sorting retains randomness among equally used sources.
        primary_items.sort(key=lambda item: source_usage.get(item.source_file_path, 0))
        overflow_items.sort(key=lambda item: source_usage.get(item.source_file_path, 0))
    logger.info(
        "prioritized unique video materials, "
        f"sources: {len(grouped_items)}, "
        f"primary clips: {len(primary_items)}, "
        f"fallback clips: {len(overflow_items)}"
    )
    return primary_items + overflow_items


def get_ffmpeg_binary():
    """
    兼容历史上直接从 video 服务读取 FFmpeg 路径的调用方。

    真正的解析逻辑已经抽到 `app.utils.utils.get_ffmpeg_binary()`，视频、语音
    和后续新增链路都应复用同一套优先级；这里保留薄包装，避免外部脚本或
    旧测试直接导入 `app.services.video.get_ffmpeg_binary` 时出现 AttributeError。
    """
    return utils.get_ffmpeg_binary()


def _get_configured_video_codec() -> str:
    """
    读取用户配置的视频编码器。

    该配置面向高级用户，用于尝试启用 NVENC/AMF/QSV/VideoToolbox 等硬件
    编码。这里刻意只允许固定白名单，避免开放任意 FFmpeg 参数后，用户填错
    参数导致输出格式不可控，甚至让生成任务在后续阶段才失败。
    """
    configured_codec = str(
        config.app.get("video_codec", _DEFAULT_VIDEO_CODEC) or _DEFAULT_VIDEO_CODEC
    ).strip()
    if configured_codec not in _SUPPORTED_VIDEO_CODECS:
        logger.warning(
            f"unsupported video codec configured: {configured_codec}, "
            f"fallback to {_DEFAULT_VIDEO_CODEC}"
        )
        return _DEFAULT_VIDEO_CODEC
    return configured_codec


@lru_cache(maxsize=16)
def _ffmpeg_encoder_exists(ffmpeg_binary: str, codec: str) -> bool:
    """
    检查当前 FFmpeg 是否声明支持指定编码器。

    这只能证明 FFmpeg 编译时包含该 encoder，不能证明当前机器硬件和驱动
    一定可用。因此实际编码失败时仍会再回退到 libx264。
    """
    try:
        result = subprocess.run(
            [ffmpeg_binary, "-hide_banner", "-encoders"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            check=False,
            timeout=10,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        logger.warning(
            "failed to inspect ffmpeg encoders, "
            f"fallback to {_DEFAULT_VIDEO_CODEC}: {str(exc)}"
        )
        return False

    if result.returncode != 0:
        logger.warning(
            "failed to inspect ffmpeg encoders, "
            f"fallback to {_DEFAULT_VIDEO_CODEC}: {(result.stderr or result.stdout or '').strip()}"
        )
        return False
    return codec in result.stdout


def _get_effective_video_codec(preferred_codec: str | None = None) -> str:
    """
    返回本次实际使用的视频编码器。

    用户选择硬件编码器时，先做 FFmpeg encoder 列表检测；如果本进程里已经
    实际编码失败过，也直接回退，避免一个任务里每个片段都重复失败。
    """
    selected_codec = preferred_codec or _get_configured_video_codec()
    if selected_codec == _DEFAULT_VIDEO_CODEC:
        return _DEFAULT_VIDEO_CODEC

    if selected_codec in _runtime_disabled_video_codecs:
        logger.warning(
            f"video codec {selected_codec} was disabled after a runtime failure, "
            f"fallback to {_DEFAULT_VIDEO_CODEC}"
        )
        return _DEFAULT_VIDEO_CODEC

    ffmpeg_binary = utils.get_ffmpeg_binary()
    if not _ffmpeg_encoder_exists(ffmpeg_binary, selected_codec):
        logger.warning(
            f"ffmpeg encoder {selected_codec} is not available, "
            f"fallback to {_DEFAULT_VIDEO_CODEC}"
        )
        return _DEFAULT_VIDEO_CODEC

    return selected_codec


def _disable_runtime_video_codec(codec: str, reason: str):
    if codec == _DEFAULT_VIDEO_CODEC:
        return
    _runtime_disabled_video_codecs.add(codec)
    logger.warning(
        f"video codec {codec} failed, fallback to {_DEFAULT_VIDEO_CODEC}. "
        f"reason: {reason}"
    )


def _get_temp_audio_dir(output_dir: str) -> str:
    """
    Return the directory to use for MoviePy's temporary audio file.

    On Windows, Windows Defender can lock files written to the task output
    directory while scanning them, causing MoviePy to fail with a
    PermissionError (WinError 32) on the TEMP_MPY_wvf_snd temp file and
    leaving the final MP4 at 0 bytes.  Using the system temp directory
    sidesteps the scan without changing behaviour on other platforms.

    On Linux/macOS/Docker the output directory is returned unchanged so
    existing behaviour is preserved.
    """
    if sys.platform == "win32":
        return tempfile.gettempdir()
    return output_dir


def _fallback_write_videofile(clip, output_file: str, failed_codec: str, reason: str, **kwargs):
    """
    硬件编码失败后用 libx264 重试，只有重试成功才禁用该硬件编码器。

    Windows 上 FFmpeg 失败原因比较复杂：可能是显卡/驱动不支持，也可能是输出
    文件被占用、目录权限、杀软拦截等通用 IO 问题。只有 libx264 能成功写出时，
    才能判断原始失败大概率来自硬件编码器本身，避免误伤后续任务。
    """
    clip.write_videofile(output_file, codec=_DEFAULT_VIDEO_CODEC, **kwargs)
    _disable_runtime_video_codec(failed_codec, reason)
    return _DEFAULT_VIDEO_CODEC


def _write_videofile_with_codec_fallback(
    clip, output_file: str, codec: str, atomic_output: bool = False, **kwargs
):
    """
    使用指定编码器写出视频，失败时自动用 libx264 重试一次。

    硬件编码器是否可用不仅取决于 FFmpeg，还取决于显卡、驱动和当前运行环境。
    生成任务不能因为高级编码器不可用而整体失败，所以这里把回退集中处理。
    """
    kwargs.setdefault("ffmpeg_params", _BT709_FFMPEG_PARAMS)
    if atomic_output:
        # Final videos can be downloaded by path while they are being rendered.
        # Keep both failed encodes and in-progress writes away from that path.
        output_dir = os.path.dirname(os.path.abspath(output_file))
        descriptor, temp_output = tempfile.mkstemp(
            prefix=f".{os.path.basename(output_file)}.",
            suffix=os.path.splitext(output_file)[1] or ".mp4",
            dir=output_dir,
        )
        os.close(descriptor)
        os.unlink(temp_output)
        try:
            used_codec = _write_videofile_with_codec_fallback(
                clip, temp_output, codec, **kwargs
            )
            os.replace(temp_output, output_file)
            return used_codec
        finally:
            try:
                os.unlink(temp_output)
            except FileNotFoundError:
                pass
            except OSError as exc:
                logger.warning(
                    f"failed to remove temporary final video: {temp_output}, "
                    f"error: {exc}"
                )

    effective_codec = _get_effective_video_codec(codec)
    try:
        clip.write_videofile(output_file, codec=effective_codec, **kwargs)
        return effective_codec
    except Exception as exc:
        if effective_codec == _DEFAULT_VIDEO_CODEC:
            raise
        return _fallback_write_videofile(
            clip,
            output_file,
            failed_codec=effective_codec,
            reason=str(exc),
            **kwargs,
        )


def _escape_ffmpeg_concat_path(file_path: str) -> str:
    # concat demuxer 使用单引号包裹路径，路径中的单引号需要先转义。
    return file_path.replace("'", "'\\''")


def _format_ffmpeg_concat_path(file_path: str) -> str:
    """
    生成 concat demuxer 文件列表中的路径。

    FFmpeg 官方文档要求 concat list 中的特殊字符和空格需要转义；Windows
    绝对路径里的反斜杠也容易被解析成转义字符。这里统一转成正斜杠形式，
    让 `C:\\Users\\...` 变成 `C:/Users/...`，再处理单引号，兼容 macOS/Linux。
    """
    absolute_path = os.path.abspath(file_path)
    # Normalize the native separator only. A backslash can be a literal
    # component of a valid POSIX path and must still identify the same file.
    return _escape_ffmpeg_concat_path(absolute_path.replace(os.sep, "/"))


def _describe_concat_output_progress(output_file: str) -> str:
    """返回输出文件当前大小的可读描述，用于拼接心跳日志。"""
    try:
        size = os.path.getsize(output_file)
    except OSError:
        # 输出文件尚未创建时同样要安全降级，不能影响拼接本身。
        return "output size not available"
    return f"output size: {size / (1024 * 1024):.2f} MB"


@contextmanager
def _stage_heartbeat(description: str):
    """
    在一个没有自身日志的耗时阶段期间，按间隔记录存活日志。

    心跳线程绑定到进入该阶段的线程，日志才会出现在所属任务的 WebUI 面板。
    阶段结束或抛出异常时停止并等待心跳线程退出，避免阶段已经结束后仍然
    写出“still running”。
    """
    started_at = time.monotonic()
    stop_event = threading.Event()

    def log_heartbeat() -> None:
        while not stop_event.wait(_STAGE_HEARTBEAT_SECONDS):
            logger.info(
                f"{description} still running: "
                f"elapsed={time.monotonic() - started_at:.0f}s"
            )

    reporter = threading.Thread(
        target=logging_utils.bind_log_scope(log_heartbeat), daemon=True
    )
    reporter.start()
    try:
        yield
    finally:
        stop_event.set()
        reporter.join(timeout=1)


def _report_clip_progress(
    progress_callback: Callable[[float], None] | None,
    covered_duration: float,
    required_duration: float,
) -> None:
    """把已覆盖的成片时长换算成 0~1 的比例并通知调用方。"""
    if progress_callback is None:
        return
    fraction = 1.0
    if required_duration > 0:
        fraction = min(1.0, covered_duration / required_duration)
    try:
        progress_callback(fraction)
    except Exception as exc:
        # 进度只是展示信息。回调失败（例如状态后端暂时不可用）不能让已经
        # 处理好的片段作废。
        logger.warning(
            "failed to report clip processing progress: "
            f"error={type(exc).__name__}, detail={exc}"
        )


def _run_concat_with_heartbeat(command: list[str], output_file: str):
    """
    阻塞等待 ffmpeg 完成，期间按间隔记录存活日志。

    ffmpeg 串联片段时没有阶段日志，`subprocess.run` 又把输出缓冲到进程退出，耗时拼接
    在日志上表现为“无输出”。记录已等待时长与输出文件大小，便于区分仍在编码与已经卡死。
    """
    started_at = time.monotonic()
    stop_event = threading.Event()

    def log_heartbeat() -> None:
        while not stop_event.wait(_FFMPEG_CONCAT_HEARTBEAT_SECONDS):
            logger.info(
                "ffmpeg concat still running: "
                f"elapsed={time.monotonic() - started_at:.0f}s, "
                f"{_describe_concat_output_progress(output_file)}"
            )

    reporter = threading.Thread(
        target=logging_utils.bind_log_scope(log_heartbeat), daemon=True
    )
    reporter.start()
    try:
        configured_timeout = config.app.get(
            "ffmpeg_concat_timeout_seconds", _DEFAULT_FFMPEG_CONCAT_TIMEOUT_SECONDS
        )
        try:
            timeout_seconds = float(configured_timeout)
        except (TypeError, ValueError) as exc:
            raise ValueError("ffmpeg_concat_timeout_seconds must be positive") from exc
        if (
            isinstance(configured_timeout, bool)
            or not math.isfinite(timeout_seconds)
            or timeout_seconds <= 0
        ):
            raise ValueError("ffmpeg_concat_timeout_seconds must be positive")

        try:
            # subprocess.run kills and waits for FFmpeg on timeout, so a stalled
            # encoder cannot leave an orphaned child or a permanently active task.
            return subprocess.run(
                command,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                check=False,
                timeout=timeout_seconds,
            )
        except subprocess.TimeoutExpired as exc:
            raise TimeoutError(
                f"ffmpeg concat exceeded {timeout_seconds:g} seconds"
            ) from exc
    finally:
        stop_event.set()


def _concat_frame_limit(max_duration: float | None) -> int | float:
    if max_duration is not None and max_duration > 0:
        # Count frames starting before the same millisecond cutoff passed to FFmpeg's -t.
        return math.ceil(Fraction(f"{max_duration:.3f}") * fps)
    return math.inf


def _concat_clips_by_stream_copy(
    clip_files: List[str],
    output_file: str,
    threads: int,
    output_dir: str,
    max_duration: float | None,
) -> None:
    """
    Join the processed clips without encoding them again, or raise.

    Clips after the end of the narration are left out. A copied H.264 stream
    cannot end at any frame, so the clip in which the narration ends is written
    once more, with the encoder settings of the other clips.
    """
    if _get_effective_video_codec() != _DEFAULT_VIDEO_CODEC:
        raise ValueError(f"only {_DEFAULT_VIDEO_CODEC} clips are copied")
    # Imported here like in _use_decoded_frame_rate: without PyAV, re-encode.
    import av

    expected = None

    def count_frames(path: str) -> int:
        """Return the number of frames, or raise if a copy cannot join the clip."""
        nonlocal expected
        with av.open(path) as container:
            stream = container.streams.video[0]
            codec = stream.codec_context
            # The extradata is the H.264 header: profile, level, size, sample
            # aspect ratio and reference frames.
            parameters = (
                codec.name, codec.extradata, stream.time_base,
                codec.pix_fmt, stream.average_rate, codec.color_range,
                codec.color_primaries, codec.color_trc, codec.colorspace,
            )
            # What the re-encode would write: limited range (1) BT.709 (1, 1, 1).
            expected = expected or (*parameters[:3], "yuv420p", fps, 1, 1, 1, 1)
            if parameters != expected:
                raise ValueError(f"stream parameters differ: {os.path.basename(path)}")
            return stream.frames

    remaining = _concat_frame_limit(max_duration)
    parts = []
    frame_total = 0
    temp_files = []

    def create_temp_file(suffix: str) -> str:
        descriptor, path = tempfile.mkstemp(
            prefix="stream-copy-", suffix=suffix, dir=output_dir or "."
        )
        os.close(descriptor)
        temp_files.append(path)
        return path

    try:
        for clip_file in clip_files:
            if remaining <= 0:
                break
            frames = count_frames(clip_file)
            if frames > remaining:
                last_clip_file = create_temp_file(".mp4")
                with _open_video_clip_quietly(clip_file) as clip:
                    _write_videofile_with_codec_fallback(
                        # Half a frame more, as MoviePy rounds the count down.
                        clip.subclipped(0, (remaining + 0.5) / fps),
                        last_clip_file,
                        codec=_DEFAULT_VIDEO_CODEC,
                        threads=threads or 2,
                        logger=None,
                        fps=fps,
                    )
                clip_file = last_clip_file
                frames = count_frames(clip_file)
            # Without its length FFmpeg takes that of the container, which can be
            # longer than the frames and would move every later clip.
            parts.append(
                f"file '{_format_ffmpeg_concat_path(clip_file)}'\n"
                f"duration {frames / fps:.6f}\n"
            )
            frame_total += frames
            remaining -= frames

        list_file = create_temp_file(".txt")
        with open(list_file, "w", encoding="utf-8") as fp:
            fp.writelines(parts)
        # The microseconds lost in these lengths add up over many clips. Put each
        # frame back on the frame grid. libx264 reorders at most two frames here,
        # so decoding starts two frames earlier.
        frame_grid = (
            f"setts=pts=round(PTS*TB*{fps})/{fps}/TB:dts=(N-2)/{fps}/TB"
        )
        result = _run_concat_with_heartbeat(
            [
                utils.get_ffmpeg_binary(), "-nostdin", "-y", "-loglevel", "error",
                "-f", "concat", "-safe", "0", "-i", list_file,
                "-map", "0:v:0", "-c", "copy", "-bsf:v", frame_grid, output_file,
            ],
            output_file,
        )
        if result.returncode != 0:
            raise RuntimeError((result.stderr or "").strip() or "ffmpeg concat failed")
        # FFmpeg can skip an unreadable clip and still report success.
        count_frames(output_file)
        with av.open(output_file) as container:
            times = sorted(
                packet.pts * packet.time_base * fps
                for packet in container.demux(video=0) if packet.pts is not None
            )
        if times != list(range(frame_total)):
            raise RuntimeError("the copied video does not match its clips")
    finally:
        delete_files(temp_files)


def concat_video_clips_with_ffmpeg(
    clip_files: List[str],
    output_file: str,
    threads: int,
    output_dir: str,
    max_duration: float | None = None,
):
    # Separate renders may share a directory. Each FFmpeg process must keep its
    # own manifest until all codec attempts finish, without overwriting or
    # deleting another render's list.
    concat_list_file = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w", encoding="utf-8", prefix="ffmpeg-concat-", suffix=".txt",
            dir=output_dir, delete=False,
        ) as fp:
            concat_list_file = fp.name
            for clip_file in clip_files:
                fp.write(f"file '{_format_ffmpeg_concat_path(clip_file)}'\n")
    except Exception:
        if concat_list_file:
            delete_files(concat_list_file)
        raise

    staged_output = None

    def build_command(codec: str) -> list[str]:
        command = [
            utils.get_ffmpeg_binary(),
            # Otherwise FFmpeg reads keys from the console it inherits: "q"
            # ends the video early and "c" waits for Enter.
            "-nostdin",
            "-y",
            "-f",
            "concat",
            "-safe",
            "0",
            "-i",
            concat_list_file,
            "-c:v",
            codec,
            "-threads",
            str(threads or 2),
            "-vf",
            _BT709_VIDEO_FILTER,
            "-pix_fmt",
            "yuv420p",
        ]
        if max_duration is not None and max_duration > 0:
            command.extend(["-t", f"{max_duration:.3f}"])
        command.append(staged_output)
        return command

    def run_concat(codec: str):
        command = build_command(codec)
        # 使用 ffmpeg 只做一次串联与编码，避免 MoviePy 逐段合并时反复重编码，
        # 从而降低画质劣化与颜色偏移风险。阻塞等待期间由心跳日志体现任务仍在运行。
        result = _run_concat_with_heartbeat(command, staged_output)
        if result.returncode != 0:
            error_message = (result.stderr or result.stdout or "").strip()
            raise RuntimeError(error_message or "ffmpeg concat failed")
        return codec

    try:
        descriptor, staged_output = tempfile.mkstemp(
            prefix=".ffmpeg-concat-",
            suffix=os.path.splitext(output_file)[1] or ".mp4",
            dir=os.path.dirname(os.path.abspath(output_file)),
        )
        os.close(descriptor)
        if config.app.get("video_concat_stream_copy", False):
            try:
                _concat_clips_by_stream_copy(
                    clip_files, staged_output, threads, output_dir, max_duration
                )
            except Exception as exc:
                logger.warning(f"stream copy concat not possible, re-encoding: {exc}")
            else:
                logger.info("concatenated clips by stream copy")
                os.replace(staged_output, output_file)
                return _DEFAULT_VIDEO_CODEC
        effective_codec = _get_effective_video_codec()
        try:
            result_codec = run_concat(effective_codec)
        except TimeoutError:
            # A hung encoder is not evidence that another codec will work. Do
            # not spend a second timeout period retrying the same input.
            raise
        except Exception as exc:
            if effective_codec == _DEFAULT_VIDEO_CODEC:
                raise
            result_codec = run_concat(_DEFAULT_VIDEO_CODEC)
            _disable_runtime_video_codec(effective_codec, str(exc))
        # Failed attempts and in-progress output stay private until FFmpeg has
        # finished. Publication errors must not trigger another codec attempt.
        if os.path.getsize(staged_output) == 0:
            raise RuntimeError("ffmpeg concat produced no output")
        os.replace(staged_output, output_file)
        return result_codec
    finally:
        delete_files([concat_list_file, staged_output])


def _sanitize_image_file(image_path: str) -> str:
    # 某些本地图片虽然能被 Pillow 打开，但会因为损坏的 EXIF/eXIf 元数据导致
    # ImageClip 在解析阶段直接抛异常。这里重新导出一份“干净图片”，把坏元数据剥离掉。
    # Bound the intermediate basename while retaining complete source identity.
    # Different extensions must not overwrite pixels, and valid long filenames
    # must not exceed the filesystem's component limit after adding a suffix.
    source_digest = hashlib.sha256(os.fsencode(os.path.abspath(image_path)))

    temp_path = ""
    try:
        with Image.open(image_path) as image:
            with ImageOps.exif_transpose(image) as upright:
                upright.load()
                # Strip metadata after applying the camera's orientation.
                # Palette transparency belongs to pixels, not removable metadata.
                mode = "RGBA" if "A" in upright.getbands() or "transparency" in upright.info else "RGB"
                if upright.mode in {"I;16", "I;16B", "I;16L"}:
                    # 16-bit grayscale samples span0..65535; an RGB cast either
                    # clips them to white or wraps when MoviePy encodes them.
                    with upright.convert("I").point(lambda value: value / 257 + 0.5) as byte_range:
                        cleaned_image = byte_range.convert("RGB")
                    if "transparency" in upright.info:
                        # Compare the PNG color key at full precision. Adjacent
                        # 16-bit samples can round to the same 8-bit shade.
                        opaque = np.asarray(upright) != upright.info["transparency"]
                        cleaned_image.putalpha(Image.fromarray(opaque))
                else:
                    cleaned_image = upright.convert(mode)
                cleaned_image.info.clear()
                source_digest.update(str(cleaned_image.size).encode())
                source_digest.update(cleaned_image.mode.encode())
                source_digest.update(cleaned_image.tobytes())
                sanitized_path = os.path.join(
                    os.path.dirname(image_path),
                    f"{source_digest.hexdigest()}.sanitized.png",
                )
                descriptor, temp_path = tempfile.mkstemp(
                    prefix=".image-sanitize-", suffix=".png",
                    dir=os.path.dirname(os.path.abspath(sanitized_path)),
                )
                os.close(descriptor)
                cleaned_image.save(temp_path)
                cleaned_image.close()
        os.replace(temp_path, sanitized_path)
        temp_path = ""
    finally:
        if temp_path:
            delete_files(temp_path)

    return sanitized_path


def _open_image_clip_with_fallback(image_path: str):
    # MoviePy does not apply camera EXIF orientation while decoding an image.
    # CMYK JPEG channels must become RGB; LA must become RGBA so MoviePy
    # creates a proper opacity mask rather than treating alpha as a color band.
    # Bilevel pixels must become byte-range RGB rather than bool values0/1.
    # PNGs without an alpha channel can mark colors as transparent, as pngquant
    # output does. MoviePy would show the color stored under those pixels.
    # Ordinary RGB inputs retain the direct path.
    try:
        with Image.open(image_path) as image:
            orientation = image.getexif().get(274, 1)
            image_mode = image.mode
            has_transparent_colors = "transparency" in image.info
    except Exception:
        orientation = 1
        image_mode = None
        has_transparent_colors = False
    if (
        orientation in range(2, 9)
        or image_mode in {"CMYK", "LA", "1", "I;16", "I;16B", "I;16L"}
        or has_transparent_colors
    ):
        sanitized_path = _sanitize_image_file(image_path)
        return ImageClip(sanitized_path), sanitized_path

    # 优先直接打开原始图片；如果因为损坏元数据失败，再尝试生成无元数据副本。
    try:
        return ImageClip(image_path), image_path
    except Exception as exc:
        logger.warning(
            f"failed to open image directly, trying sanitized copy: {image_path}, error: {str(exc)}"
        )
        sanitized_path = _sanitize_image_file(image_path)
        return ImageClip(sanitized_path), sanitized_path


def _video_stream_end(
    stream, container, units_per_second: int, moviepy_duration: float
) -> float | None:
    """Recover a picture end lost to rounding or hidden by a longer soundtrack."""
    if container.start_time is None or container.duration is None:
        return None
    if stream.start_time is None or not stream.time_base or (stream.duration or 0) <= 0:
        return None
    duration = stream.duration * stream.time_base
    # A short duration tag must not cut off frames known to be in the stream.
    if stream.guessed_rate and round(duration * stream.guessed_rate) < stream.frames:
        return None
    container_start = Fraction(container.start_time, units_per_second)
    end = stream.start_time * stream.time_base - container_start + duration
    if end > moviepy_duration:
        # MoviePy can report ten frames at 30 fps as 0.33 s and write only nine.
        # Only recover that fraction when frame count, stream and container agree.
        if (
            not stream.guessed_rate
            or duration * stream.guessed_rate != stream.frames
            or round(float(end), 2) != moviepy_duration
            or abs(end * units_per_second - container.duration) > 1
        ):
            return None
    elif not container.streams.audio or math.ceil(end * units_per_second) >= container.duration:
        # Rounding up to hundredths is not evidence of an audio tail.
        return None
    # MoviePy truncates duration * fps. Rounding 245/30 down loses frame 245.
    seconds = float(end)
    return math.nextafter(seconds, math.inf) if seconds < end else seconds


def _use_decoded_video_timing(clip, video_path: str) -> None:
    """
    Read footage at the rate FFmpeg decodes it and stop at the end of the picture.

    MoviePy finds a frame by its number, counted at the average rate of the
    file. FFmpeg sends it a constant rate instead, repeating frames where the
    footage has few. A screen recording with 24.5 fps on average can arrive at
    60 fps, so it played 2.5 times slower and its end was never shown. PyAV
    applies FFmpeg's own rule for that rate. It is not always the "tbr" value
    MoviePy can read, which is 90000 for some files with uneven timestamps.
    """
    reader = getattr(clip, "reader", None)
    if reader is None:
        return
    try:
        import av

        with av.open(video_path) as container:
            stream = container.streams.best("video")
            rate = float(stream.guessed_rate or 0)
            video_end = None
            # With audio=False, the footage ends with the picture. The rounded
            # container duration can lose a frame or include discarded audio.
            if clip.audio is None:
                video_end = _video_stream_end(stream, container, av.time_base, reader.duration)
    except Exception as exc:
        logger.debug(f"keep MoviePy timing for {video_path}: {exc}")
        return

    change_duration = video_end is not None and video_end > 0
    change_rate = rate > 0 and rate != reader.fps
    if change_duration:
        reader.duration = clip.duration = clip.end = video_end
    if change_rate:
        logger.debug(
            f"variable frame rate video: path={video_path}, "
            f"average={reader.fps:.2f} fps, decoded={rate:.2f} fps"
        )
        reader.fps = clip.fps = rate
    if change_duration or change_rate:
        reader.n_frames = int(reader.duration * reader.fps)


# PyAV reports color tags as ITU-T H.273 numbers. 2 means that the tag is missing.
_HDR_TRANSFERS = {16: "smpte2084", 18: "arib-std-b67"}
_COLOR_UNSPECIFIED = 2
# Reference white is 203 nits (ITU-R BT.2408) and becomes 1.0. The curve keeps darker
# colors as they are and compresses highlights of up to 1000 nits into the rest.
_HDR_TO_SDR_FILTER = (
    "zscale={source}:t=linear:p=709:m=gbr:npl=203,"
    "format=gbrpf32le,tonemap=mobius:desat=0:peak=4.926,zscale=t=709,format=gbrp"
)


def _hdr_source_options(video_path: str) -> str | None:
    """Describe the colors of HDR footage as zscale input options, or return None."""
    try:
        import av

        with av.open(video_path) as container:
            tags = {
                (codec.color_trc, codec.color_primaries, codec.colorspace)
                for codec in (
                    stream.codec_context
                    for stream in container.streams.video
                    if not stream.disposition & av.stream.Disposition.attached_pic
                )
            }
    except Exception as exc:
        logger.debug(f"cannot read the color tags of {video_path}: {exc}")
        return None
    # FFmpeg chooses the track that MoviePy reads, so all of them have to agree.
    if len(tags) != 1:
        return None
    transfer, primaries, matrix = tags.pop()
    if transfer not in _HDR_TRANSFERS:
        return None
    options = f"tin={_HDR_TRANSFERS[transfer]}"
    # HLG can also be recorded with BT.709 colors, so only fill in what is missing.
    if primaries == _COLOR_UNSPECIFIED:
        options += ":pin=2020"
    if matrix == _COLOR_UNSPECIFIED:
        options += ":min=2020_ncl"
    return options


class _HdrVideoReader(FFMPEG_VideoReader):
    """Read HDR footage in the BT.709 colors that the rest of the pipeline expects."""

    def __init__(self, filename: str, source_options: str):
        self._filter = _HDR_TO_SDR_FILTER.format(source=source_options)
        super().__init__(filename, decode_file=False)

    def initialize(self, start_time=0):
        # MoviePy has no option for a filter. Apart from the filter, this is its own
        # command, with the same program and seek, so that it returns the same frames.
        self.close(delete_lastread=False)
        self.pos = self.get_frame_number(start_time)
        source = ["-i", ffmpeg_escape_filename(self.filename)]
        if self.pos:
            start_time = self.pos / self.fps - 0.00001
            offset = min(1, start_time)
            source = [
                "-ss", f"{start_time - offset:.6f}", *source, "-ss", f"{offset:.6f}",
            ]
        command = [
            FFMPEG_BINARY, *source, "-loglevel", "error",
            "-f", "image2pipe",
            "-vf", f"{self._filter},scale={self.size[0]}:{self.size[1]}",
            "-sws_flags", self.resize_algo, "-pix_fmt", self.pixel_format,
            "-vcodec", "rawvideo", "-",
        ]
        self.proc = subprocess.Popen(
            command,
            **cross_platform_popen_params(
                {
                    "bufsize": self.bufsize,
                    "stdout": subprocess.PIPE,
                    "stderr": subprocess.PIPE,
                    "stdin": subprocess.DEVNULL,
                }
            ),
        )
        self.last_read = self.read_frame()


def _convert_hdr_to_sdr(clip, video_path: str) -> None:
    """
    Tone-map HDR footage, which iPhones record by default, while it is decoded.

    MoviePy converts the pixels to RGB but ignores the HLG or PQ curve and the wider
    primaries. The rendered video is tagged BT.709, so it would show them gray and flat.
    """
    source_options = _hdr_source_options(video_path)
    if source_options is None:
        return
    try:
        reader = _HdrVideoReader(video_path, source_options)
    except OSError as exc:
        # The zscale filter needs an FFmpeg build with zimg.
        logger.warning(
            f"cannot convert HDR video to SDR, its colors will look washed out: "
            f"path={video_path}, error={exc}"
        )
        return
    clip.reader.close()
    clip.reader = reader


_moviepy_reader_open_lock = threading.Lock()


def _open_video_clip_quietly(video_path: str, audio: bool = False) -> VideoFileClip:
    """
    安静地打开视频文件，避免 MoviePy 2.1.x 把 ffmpeg 探测信息直接打印到 stdout。

    背景：
    当前依赖版本的 `FFMPEG_VideoReader` 内部存在 `print(self.infos)` 和
    `print(ffmpeg command)`，读取无音轨的中间视频时会输出
    `audio_found: False`。这只是输入素材 metadata，不代表最终成片没有音频，
    但会误导 WebUI/终端用户以为生成失败。

    实现：
    1. 只在打开 VideoFileClip 的短窗口内重定向 stdout；
    2. 默认 `audio=False`，因为项目视频素材阶段不需要保留素材原声，
       最终音频会在 `generate_video()` 阶段统一挂载；
    3. 如果依赖库确实输出了内容，降级为 debug 日志，便于必要时排查。
    """
    captured_stdout = io.StringIO()
    # redirect_stdout changes process-wide state. Overlapping reader opens can
    # restore each other's capture buffers instead of the original stdout.
    # Serialize this short construction window; clip processing stays parallel.
    with _moviepy_reader_open_lock:
        with redirect_stdout(captured_stdout):
            clip = VideoFileClip(video_path, audio=audio)

    moviepy_stdout = captured_stdout.getvalue().strip()
    if moviepy_stdout:
        logger.debug(
            "suppressed MoviePy video reader stdout for "
            f"{video_path}, chars: {len(moviepy_stdout)}"
        )

    _convert_hdr_to_sdr(clip, video_path)
    _use_decoded_video_timing(clip, video_path)
    return clip


_VIDEO_COPY_SUFFIX = "copy.mkv"


def _copy_video_with_duration(video_path: str) -> str:
    """
    Copy the picture of a recording into a file that states its duration.

    MoviePy cannot open a video that does not. Browsers that record a WebM file in
    parts leave the duration out, and so does an MKV recorder that is interrupted.
    The picture is not encoded again.
    """
    source_path = os.path.abspath(video_path)
    source = os.stat(source_path)
    source_identity = f"{source_path}|{source.st_size}|{source.st_mtime_ns}"
    source_digest = hashlib.sha256(os.fsencode(source_identity)).hexdigest()
    copied_path = os.path.join(
        os.path.dirname(source_path), f"{source_digest}.{_VIDEO_COPY_SUFFIX}"
    )
    if os.path.isfile(copied_path):
        return copied_path

    descriptor, temp_path = tempfile.mkstemp(
        prefix=".video-copy-", suffix=".mkv", dir=os.path.dirname(copied_path)
    )
    os.close(descriptor)
    try:
        subprocess.run(
            [
                utils.get_ffmpeg_binary(), "-nostdin", "-v", "error", "-y",
                # Same limits as for uploads. They also keep images out.
                "-protocol_whitelist", "file,pipe",
                "-format_whitelist", "mov,avi,flv,matroska",
                "-i", source_path, "-map", "0:V:0", "-c", "copy", temp_path,
            ],
            capture_output=True,
            check=True,
            timeout=_DEFAULT_FFMPEG_CONCAT_TIMEOUT_SECONDS,
        )  # fmt: skip
        os.replace(temp_path, copied_path)
        temp_path = ""
    finally:
        if temp_path:
            delete_files(temp_path)
    return copied_path


def _open_video_clip_with_fallback(video_path: str):
    try:
        return _open_video_clip_quietly(video_path), video_path
    except OSError:
        copied_path = _copy_video_with_duration(video_path)
        logger.info(f"opening a copy of {video_path} that states its duration")
        return _open_video_clip_quietly(copied_path), copied_path


def close_clip(clip):
    if clip is None:
        return
        
    try:
        # close main resources
        if hasattr(clip, 'reader') and clip.reader is not None:
            clip.reader.close()
            
        # close audio resources
        if hasattr(clip, 'audio') and clip.audio is not None:
            if hasattr(clip.audio, 'reader') and clip.audio.reader is not None:
                clip.audio.reader.close()
            del clip.audio
            
        # close mask resources
        if hasattr(clip, 'mask') and clip.mask is not None:
            if hasattr(clip.mask, 'reader') and clip.mask.reader is not None:
                clip.mask.reader.close()
            del clip.mask
            
        # handle child clips in composite clips
        if hasattr(clip, 'clips') and clip.clips:
            for child_clip in clip.clips:
                if child_clip is not clip:  # avoid possible circular references
                    close_clip(child_clip)
            
        # clear clip list
        if hasattr(clip, 'clips'):
            clip.clips = []
            
    except Exception as e:
        logger.error(f"failed to close clip: {str(e)}")
    
    del clip
    gc.collect()

def delete_files(files: List[str] | str):
    if isinstance(files, str):
        files = [files]

    # 循环补足视频时，同一个临时片段路径会在 FFmpeg 拼接列表中出现多次。
    # 拼接必须保留重复项，但清理只能删除一次；这里按原顺序统一去重，让所有
    # 调用方都获得幂等行为，也避免首次删除成功后连续输出 FileNotFoundError。
    unique_files = dict.fromkeys(file for file in files if file)
    for file in unique_files:
        try:
            os.remove(file)
        except FileNotFoundError:
            # 清理动作允许文件已经不存在，例如 FFmpeg 失败路径或并发清理已经
            # 回收文件；这不是需要用户处理的问题，不应污染生成日志。
            continue
        except OSError as e:
            # 权限、只读文件系统或磁盘异常会留下真实临时文件，保留 warning
            # 便于根据具体路径和系统错误定位环境问题。
            logger.warning(f"failed to delete temporary file {file}: {str(e)}")


def get_bgm_file(bgm_type: str = "random", bgm_file: str = ""):
    if not bgm_type:
        return ""

    if bgm_file:
        try:
            resolved_bgm_file = bgm_service.resolve_bgm_file(bgm_file)
        except ValueError as exc:
            # API 请求里的 bgm_file 来自用户输入，只允许解析到用户 BGM 或内置
            # 歌曲目录，阻止 MoviePy 读取配置、密钥等任意服务器文件。
            logger.warning(
                f"reject unsafe bgm file: {bgm_file}, error: {str(exc)}"
            )
            return ""
        return resolved_bgm_file

    if bgm_type == "random":
        files = bgm_service.list_bgm_files()
        # 当背景音乐目录为空时，直接回退为“不使用 BGM”，避免 random.choice([]) 抛异常。
        if not files:
            logger.warning("no background music files found")
            return ""
        return random.choice(files)

    return ""


def _fit_clip_to_canvas(
    clip,
    *,
    target_width: int,
    target_height: int,
    fit_mode: VideoFitMode | str = VideoFitMode.cover,
):
    """Resize a clip to an exact canvas using cover/crop or contain/letterbox."""
    source_width, source_height = (int(value) for value in clip.size)
    target_width = int(target_width)
    target_height = int(target_height)
    if min(source_width, source_height, target_width, target_height) <= 0:
        raise ValueError(
            "video dimensions must be positive: "
            f"source={source_width}x{source_height}, "
            f"target={target_width}x{target_height}"
        )

    mode = VideoFitMode(fit_mode)
    if (source_width, source_height) == (target_width, target_height):
        return clip

    # Exact aspect-ratio matches do not need either a crop or a background.
    if source_width * target_height == source_height * target_width:
        return clip.resized(new_size=(target_width, target_height))

    width_scale = target_width / source_width
    height_scale = target_height / source_height

    if mode == VideoFitMode.cover:
        # ceil guarantees the resized clip covers the complete canvas despite
        # floating-point rounding. Any excess is removed symmetrically.
        scale_factor = max(width_scale, height_scale)
        resized_width = max(target_width, math.ceil(source_width * scale_factor))
        resized_height = max(target_height, math.ceil(source_height * scale_factor))
        resized_clip = clip.resized(new_size=(resized_width, resized_height))
        crop_x = max(0, (resized_width - target_width) // 2)
        crop_y = max(0, (resized_height - target_height) // 2)
        return resized_clip.cropped(
            x1=crop_x,
            y1=crop_y,
            width=target_width,
            height=target_height,
        )

    # contain preserves the legacy behavior: show the complete source frame,
    # centered over a black canvas when the aspect ratios differ.
    scale_factor = min(width_scale, height_scale)
    resized_width = max(1, min(target_width, int(source_width * scale_factor)))
    resized_height = max(1, min(target_height, int(source_height * scale_factor)))
    resized_clip = clip.resized(
        new_size=(resized_width, resized_height)
    ).with_position("center")
    # The composite's own black background is the letterbox canvas. It is
    # opaque, so MoviePy does not build and encode a full-frame transparency
    # mask for every frame.
    return video_effects.OpaqueCompositeVideoClip(
        [resized_clip], size=(target_width, target_height)
    ).with_duration(clip.duration)


def combine_videos(
    combined_video_path: str,
    video_paths: List[str],
    audio_file: str,
    video_aspect: VideoAspect = VideoAspect.portrait,
    video_concat_mode: VideoConcatMode = VideoConcatMode.random,
    video_transition_mode: VideoTransitionMode = None,
    max_clip_duration: int = 5,
    threads: int = 2,
    clip_speed: float = 1.0,
    video_fit_mode: VideoFitMode = VideoFitMode.cover,
    source_usage: dict[str, int] | None = None,
    source_groups: dict[str, str] | None = None,
    used_video_paths: List[str] | None = None,
    progress_callback: Callable[[float], None] | None = None,
) -> str:
    # Direct callers and persisted tasks can still supply the raw string.
    # Normalize it once for all downstream enum access.
    video_concat_mode = VideoConcatMode(video_concat_mode or VideoConcatMode.random)
    audio_clip = AudioFileClip(audio_file)
    try:
        # 这里只需要读取旁白音频时长来决定素材视频拼接长度；后续不会再使用
        # audio_clip。读取完成后立即关闭，避免早退或异常路径泄漏文件句柄。
        audio_duration = audio_clip.duration
    finally:
        close_clip(audio_clip)
    logger.info(f"audio duration: {audio_duration} seconds")
    logger.info(f"maximum clip duration: {max_clip_duration} seconds")
    required_video_duration = _get_required_video_duration(audio_duration)
    logger.info(
        f"required video duration: {required_video_duration:.2f} seconds "
        f"(audio duration + {_VIDEO_DURATION_SAFETY_MARGIN:.2f}s safety margin)"
    )

    # 兼容 API 直接调用时未传转场模式的情况，避免后续访问 .value 时崩溃。
    transition_value = getattr(video_transition_mode, "value", video_transition_mode)
    normalized_clip_speed = utils.normalize_clip_speed(clip_speed)
    if normalized_clip_speed != 1.0:
        # 只记录一次最终生效值，既方便定位 API 越界参数被归一化的问题，
        # 也避免在逐片段热路径中重复输出相同日志。
        logger.info(f"clip playback speed: {normalized_clip_speed:.2f}x")
    # max_clip_duration 约束的是成片里的最终播放时长，而不是源视频读取时长。
    # MoviePy 以 0.5 倍速播放 1.5 秒源画面会得到 3 秒片段，以 2 倍速播放
    # 6 秒源画面同样会得到 3 秒片段。因此切片前必须按速度反推源时长；如果
    # 仍固定读取 3 秒再慢放、裁剪，下一段却从源视频第 3 秒开始，会跳过中间
    # 1.5 秒画面。该计算同时保证不同速度下的源时间线连续且无重叠。
    source_clip_duration = max_clip_duration * normalized_clip_speed
    output_dir = os.path.dirname(combined_video_path)

    aspect = VideoAspect(video_aspect)
    fit_mode = VideoFitMode(video_fit_mode)
    video_width, video_height = aspect.to_resolution()

    processed_clips = []
    subclipped_items = []
    # Sequential mode plays the first slice of every source before the others.
    # The other slices wait here and fill only the time that the first slices
    # leave, so footage repeats only after every slice has played.
    later_items: dict[str, list[SubClippedVideoClip]] = {}
    video_duration = 0
    for video_path in video_paths:
        clip = None
        try:
            clip = _open_video_clip_quietly(video_path)
            clip_duration = float(clip.duration)
            clip_w, clip_h = clip.size
            if (
                not math.isfinite(clip_duration)
                or clip_duration <= 0
                or not all(
                    math.isfinite(float(dimension)) and float(dimension) > 0
                    for dimension in (clip_w, clip_h)
                )
            ):
                raise ValueError("invalid video duration or dimensions")
        except Exception as exc:
            logger.warning(
                f"skipping unreadable video source: path={video_path}, error={exc}"
            )
            continue
        finally:
            close_clip(clip)
        
        start_time = 0
        segments = []

        while start_time < clip_duration:
            end_time = min(start_time + source_clip_duration, clip_duration)

            # 保留所有有效分段。
            # 这样既不会丢掉“整段视频本身就短于 max_clip_duration”的素材，
            # 也不会吞掉长视频最后剩下的一小段尾部内容。
            if end_time > start_time:
                segments.append(
                    SubClippedVideoClip(
                        file_path=video_path,
                        start_time=start_time,
                        end_time=end_time,
                        width=clip_w,
                        height=clip_h,
                        source_file_path=video_path,
                    )
                )

            start_time = end_time

        if video_concat_mode.value == VideoConcatMode.sequential.value:
            subclipped_items.append(segments[0])
            later_items[video_path] = segments[1:]
        else:
            subclipped_items.extend(segments)

    subclipped_items = _prioritize_unique_source_clips(
        subclipped_items=subclipped_items,
        concat_mode=video_concat_mode,
        **({"source_usage": source_usage, "source_groups": source_groups}
           if source_usage is not None else {}),
    )
    # Sequential mode appends its later slices after this index. They only fill
    # narration that the first slices leave uncovered.
    first_item_count = len(subclipped_items)
    if later_items:
        # One more slice of each source per round, in the order the first slices play.
        sources = dict.fromkeys(item.source_file_path for item in subclipped_items)
        rounds = itertools.zip_longest(*(later_items[source] for source in sources))
        subclipped_items += [item for row in rounds for item in row if item is not None]
        
    logger.debug(f"total subclipped items: {len(subclipped_items)}")
    
    # Add downloaded clips over and over until the duration of the audio (max_duration) has been reached
    def process_one_clip(indexed_item):
        """把一个源片段裁剪、变速、转场后写出，失败时返回 None。"""
        index, subclipped_item = indexed_item
        source_clip = None
        clip = None
        clip_file = None
        try:
            logger.debug(
                f"processing clip {index + 1}: {subclipped_item.width}x{subclipped_item.height}, "
                f"source: {os.path.basename(subclipped_item.source_file_path)}"
            )
            source_clip = _open_video_clip_quietly(subclipped_item.file_path)
            clip = source_clip.subclipped(
                subclipped_item.start_time, subclipped_item.end_time
            )
            # 播放速度属于素材本身属性，应在转场前应用。这样 Fade/Slide 等一秒转场
            # 不会跟随素材速度变成 0.5 秒或 2 秒；后续最大时长裁剪继续作为
            # 浮点误差或异常素材时长的安全兜底，保证最终片段不突破配置上限。
            if normalized_clip_speed != 1.0:
                clip = clip.with_speed_scaled(normalized_clip_speed)
            # Normalize every source clip before transitions are applied. In cover mode
            # the clip fills the canvas and the excess edges are cropped; contain keeps
            # the complete source frame and uses black bars for the unused area.
            clip_w, clip_h = clip.size
            if clip_w != video_width or clip_h != video_height:
                clip_ratio = clip.w / clip.h
                video_ratio = video_width / video_height
                logger.debug(
                    "resizing clip, "
                    f"source: {clip_w}x{clip_h}, ratio: {clip_ratio:.2f}, "
                    f"target: {video_width}x{video_height}, ratio: {video_ratio:.2f}, "
                    f"fit_mode: {fit_mode.value}"
                )
                clip = _fit_clip_to_canvas(
                    clip,
                    target_width=video_width,
                    target_height=video_height,
                    fit_mode=fit_mode,
                )

            shuffle_side = random.choice(["left", "right", "top", "bottom"])
            # Short footage and faster playback can leave less than one second.
            # Keep the chosen transition inside the rendered clip's timeline.
            transition_duration = min(1.0, clip.duration)
            if transition_value == VideoTransitionMode.fade_in.value:
                clip = video_effects.fadein_transition(clip, transition_duration)
            elif transition_value == VideoTransitionMode.fade_out.value:
                clip = video_effects.fadeout_transition(clip, transition_duration)
            elif transition_value == VideoTransitionMode.slide_in.value:
                clip = video_effects.slidein_transition(clip, transition_duration, shuffle_side)
            elif transition_value == VideoTransitionMode.slide_out.value:
                clip = video_effects.slideout_transition(clip, transition_duration, shuffle_side)
            elif transition_value == VideoTransitionMode.zoom_in.value:
                clip = video_effects.zoomin_transition(clip, 1)
            elif transition_value == VideoTransitionMode.zoom_out.value:
                clip = video_effects.zoomout_transition(clip, 1)
            elif transition_value == VideoTransitionMode.shuffle.value:
                transition_funcs = [
                    lambda c: video_effects.fadein_transition(c, transition_duration),
                    lambda c: video_effects.fadeout_transition(c, transition_duration),
                    lambda c: video_effects.slidein_transition(c, transition_duration, shuffle_side),
                    lambda c: video_effects.slideout_transition(c, transition_duration, shuffle_side),
                    lambda c: video_effects.zoomin_transition(c, 1),
                    lambda c: video_effects.zoomout_transition(c, 1),
                ]
                shuffle_transition = random.choice(transition_funcs)
                clip = shuffle_transition(clip)

            # At 1.4x, a full 3 second clip is 3 * 1.4 / 1.4 = 2.9999999999999996
            # seconds, which MoviePy would write as 89 frames instead of 90.
            if clip.duration != max_clip_duration and clip.duration > max_clip_duration - 1e-9:
                clip = clip.subclipped(0, max_clip_duration)

            # MoviePy writes int(duration * fps) frames, so the file can be up to
            # one frame shorter than clip.duration. Count the frames that are
            # written. Over many clips the difference exceeds the safety margin,
            # and the video ends before the narration.
            frame_count = int(clip.duration * fps)
            if not frame_count:
                # The slice would be an MP4 without frames, and covers nothing.
                logger.debug(
                    f"skipping clip {index + 1}: {clip.duration:.3f}s is shorter "
                    "than one frame"
                )
                return None

            # Write each candidate clip to a unique temporary file. Threads must not
            # share the same output path.
            # Distinct combinations can share a task/output directory. Reserve
            # an owned path so their encoders and cleanup never share a clip.
            with tempfile.NamedTemporaryFile(
                dir=output_dir or ".", prefix="temp-clip-", suffix=".mp4", delete=False
            ) as temporary_clip:
                clip_file = temporary_clip.name
            _write_videofile_with_codec_fallback(
                clip,
                clip_file,
                codec=_get_configured_video_codec(),
                logger=None,
                fps=fps,
            )

            clip_duration_saved = frame_count / fps
            processed_clip = SubClippedVideoClip(
                file_path=clip_file,
                duration=clip_duration_saved,
                width=clip_w,
                height=clip_h,
                source_file_path=subclipped_item.source_file_path,
            )
            clip_file = None
            return processed_clip
        except Exception as exc:
            logger.error(f"failed to process clip: {str(exc)}")
            return None
        finally:
            # The derived clip shares its FFmpeg reader with the source. If
            # subclipping itself failed, close the original source instead.
            close_clip(clip if clip is not None else source_clip)
            # MoviePy may leave a truncated MP4 even when encoding raises. It
            # was never returned, so concat cleanup cannot see it.
            # Close the reader first so Windows can remove the partial file.
            if clip_file:
                delete_files(clip_file)

    # 片段始终在线程池里处理。逐片段日志是这一阶段唯一的进度信息，绑定到
    # 发起合成的线程后，WebUI 的任务日志才能收集到它们。
    process_clip_in_task_scope = logging_utils.bind_log_scope(process_one_clip)
    clip_processing_workers = 1
    if len(subclipped_items) >= 2:
        clip_processing_workers = min(_get_clip_processing_concurrency(), len(subclipped_items))
    with ThreadPoolExecutor(
        max_workers=clip_processing_workers,
        thread_name_prefix="clip-process",
    ) as executor:
        next_candidate_index = 0
        while (
            next_candidate_index < len(subclipped_items)
            and video_duration < required_video_duration
        ):
            remaining_duration = required_video_duration - video_duration
            batch = []
            batch_duration = 0.0
            candidate_index = next_candidate_index
            while candidate_index < len(subclipped_items) and batch_duration < remaining_duration:
                if (
                    candidate_index >= first_item_count
                    and video_duration + batch_duration >= audio_duration
                ):
                    # The narration is covered, so this slice would start where the
                    # final max_duration cut ends the video. As on main, the loop below
                    # fills the safety margin with a clip that is already encoded.
                    break
                subclipped_item = subclipped_items[candidate_index]
                source_duration = subclipped_item.end_time - subclipped_item.start_time
                output_duration = min(
                    max_clip_duration,
                    source_duration / normalized_clip_speed,
                )
                batch.append((candidate_index, subclipped_item))
                batch_duration += output_duration
                candidate_index += 1
            if not batch:
                break
            for processed_clip in executor.map(process_clip_in_task_scope, batch):
                if processed_clip is None:
                    continue
                processed_clips.append(processed_clip)
                video_duration += processed_clip.duration
                # 每段 4K 素材要处理十几秒，逐段报告覆盖时长，日志和进度条
                # 才能反映这一阶段仍在推进。
                logger.info(
                    f"processed clip {len(processed_clips)}: "
                    f"{video_duration:.1f} of {required_video_duration:.1f}s covered"
                )
                _report_clip_progress(
                    progress_callback, video_duration, required_video_duration
                )
            next_candidate_index = candidate_index
    
    # loop processed clips until the video duration covers the audio duration and the small safety margin.
    if video_duration < required_video_duration:
        logger.warning(
            f"video duration ({video_duration:.2f}s) is shorter than required duration "
            f"({required_video_duration:.2f}s), looping clips to match audio length."
        )
        base_clips = processed_clips.copy()
        for clip in itertools.cycle(base_clips):
            if video_duration >= required_video_duration:
                break
            processed_clips.append(clip)
            video_duration += clip.duration
        logger.info(
            f"video duration: {video_duration:.2f}s, audio duration: {audio_duration:.2f}s, "
            f"required duration: {required_video_duration:.2f}s, "
            f"looped {len(processed_clips)-len(base_clips)} clips"
        )
     
    # merge video clips progressively, avoid loading all videos at once to avoid memory overflow
    logger.info("starting clip merging process")
    if not processed_clips:
        if video_paths:
            raise RuntimeError("no readable video clips available for merging")
        logger.warning("no clips available for merging")
        return combined_video_path
    
    clip_files = [clip.file_path for clip in processed_clips]
    logger.info(f"concatenating {len(clip_files)} clips with ffmpeg")
    try:
        concat_video_clips_with_ffmpeg(
            clip_files=clip_files,
            output_file=combined_video_path,
            threads=threads,
            output_dir=output_dir,
            max_duration=audio_duration,
        )
        if used_video_paths is not None:
            # Exclude safety-margin clips that FFmpeg trims entirely from the output.
            remaining = _concat_frame_limit(audio_duration)
            for clip in processed_clips:
                if remaining <= 0:
                    break
                used_video_paths.append(clip.source_file_path)
                remaining -= round(clip.duration * fps)
    finally:
        # FFmpeg failures and timeouts must not strand one encoded MP4 per clip.
        # Repeated clips share a path; delete_files already deduplicates them.
        delete_files(clip_files)
            
    logger.info("video combining completed")
    return combined_video_path


def wrap_text(text, max_width, font="Arial", fontsize=60, *, shaped=None, fallbacks=None):
    # 字幕换行必须在真正创建 TextClip 前完成，否则 MoviePy 只会按原始文本
    # 计算渲染区域。这里用 PIL 按当前字体和字号测量宽度，确保每一行都尽量
    # 控制在视频可用宽度内，避免大字号或中文长句直接溢出画面。
    # 含阿拉伯字母的字幕整段由 khatt 整形绘制（见 subtitle_shaping），手工
    # 换行拆出的每一行（包括其中的英文翻译行）都要按 khatt 测量。
    if shaped is None:
        shaped = subtitle_shaping.needs_shaping(text, font)
    if "\n" in text:
        # Hard breaks in SRT text are separate layout lines. Measuring a token
        # across a newline makes Pillow count both lines as one wide string,
        # then character wrapping can split an otherwise fitting word.
        wrapped_lines = [
            wrap_text(
                line, max_width, font=font, fontsize=fontsize, shaped=shaped, fallbacks=fallbacks
            )
            for line in text.split("\n")
        ]
        return "\n".join(line for line, _ in wrapped_lines), sum(
            height for _, height in wrapped_lines
        )

    # 阿拉伯字母文本必须按整形后的字形、并用实际绘制时的字体（缺字时的
    # 后备字体）测量，换行和高度才与最终字幕一致；Pillow 未整形时测得的是
    # 断开的独立字形宽度。手工换行的每一行本就是独立段落（如阿拉伯语下面
    # 跟一行英文翻译），自动折出的行则带上原段落的方向标记，测量时也带上
    # 它，使测量与渲染方向一致。后备字体画不出的字符（如夹杂的中文）由所选
    # 字体绘制，测量时同样计入（见 subtitle_shaping.fallback_fonts）。
    direction_mark = ""
    if shaped:
        selected_font = font
        font, _ = subtitle_shaping.resolve_font(font, text)
        if fallbacks is None:
            fallbacks = subtitle_shaping.fallback_fonts(font, selected_font, text=text)
        if text.strip():
            direction_mark = subtitle_shaping.direction_mark(text)
    shaped_font_path = font
    font = ImageFont.truetype(font, fontsize)
    max_width = int(max_width)

    # getbbox() 返回的是“当前字形的可见墨迹高度”，并不是字体行高。例如只含
    # A、m、n 等无下伸部字符的英文会缺少 descent，多行时这个误差会逐行累积，
    # 最终让 TextClip 的最后一行被画布裁掉。ascent + descent 来自字体自身，
    # 不受具体语种和字符组合影响，也与 MoviePy 的 baseline 绘制模型一致。
    ascent, descent = font.getmetrics()
    line_height = int(ascent + descent)
    if line_height <= 0:
        # 正常 TrueType/OpenType 字体不会进入这里；保留可诊断日志和字号兜底，
        # 避免损坏或非常规字体返回异常 metrics 后生成零高度字幕。
        logger.warning(
            "invalid subtitle font metrics, fallback to font size: "
            f"ascent={ascent}, descent={descent}, fontsize={fontsize}"
        )
        line_height = max(1, int(fontsize))

    def get_text_size(inner_text):
        inner_text = inner_text.strip()
        if not inner_text:
            return 0, line_height
        if shaped:
            width = subtitle_shaping.text_width(
                direction_mark + inner_text, shaped_font_path, fontsize, fallbacks
            )
            return width, line_height
        left, top, right, bottom = font.getbbox(inner_text)
        # bbox 仍适合测量换行所需的实际宽度；高度必须始终使用稳定字体行高。
        return right - left, line_height

    width, height = get_text_size(text)
    if width <= max_width:
        # SRT 条目允许作者手工换行。即使整段文本在宽度上不需要再次折行，
        # 画布高度仍必须按现有行数计算，否则第二行及后续行会被裁掉。
        return direction_mark + text, (text.count("\n") + 1) * line_height

    # Indic viramas (and ZWJ) link the next consonant into a conjunct
    # (Bengali ক্ষ = ক + ্ + ষ); splitting after one breaks the cluster.
    linkers = {"\u094d", "\u09cd", "\u0a4d", "\u0acd", "\u0b4d",
               "\u0bcd", "\u0c4d", "\u0ccd", "\u0d4d", "\u0dca", "\u200d"}

    def attached_text_units(token):
        units = []
        for char in token:
            if units and (
                unicodedata.category(char).startswith("M")
                # Thai SARA AM and Lao AM are letters (Lo) but stay with
                # the preceding consonant and any tone mark.
                or char in "\u0e33\u0eb3"
                or units[-1][-1] in linkers
                # Hangul vowels and final consonants can complete a syllable.
                # Use NFC only to test the boundary, keeping the original letters.
                or (
                    "\u1161" <= char <= "\u11c2"
                    and len(unicodedata.normalize("NFC", units[-1] + char)) == 1
                )
            ):
                units[-1] += char
            else:
                units.append(char)
        return units

    line_start_punctuation = "，。！？；：、,.!?;:)]}）】》」』”’"
    line_end_punctuation = "([{（【《「『“‘"

    def is_wide(unit):
        return unicodedata.east_asian_width(unit[0]) in {"W", "F"}

    def unbroken_text_units(line, keep_words=True):
        # Chinese and Japanese put no spaces around an English word or a number,
        # as in "去Starbucks买咖啡" and "卖出1,250,000杯". A line may end between any
        # two of their characters, but not inside the word or the number, before a
        # closing mark or after an opening mark: "《Starbucks》" is one unit.
        units = []
        previous = " "
        in_word = False
        characters = attached_text_units(line)
        for index, unit in enumerate(characters):
            closes = unit[0] in line_start_punctuation
            # Fullwidth letters and digits form words too. A fullwidth comma
            # or colon joins digits in ２７，７４０ or １０：３０, but not phrases.
            numeric_separator = (
                unit in "，．："
                and previous[0].isdecimal()
                and index + 1 < len(characters)
                and characters[index + 1][0].isdecimal()
            )
            is_word = not unit.isspace() and (
                not is_wide(unit)
                or (unit[0].isalnum() and unicodedata.east_asian_width(unit[0]) == "F")
                or numeric_separator
                or unit == "％"
            )
            if (
                not unit.isspace()
                and not previous.isspace()
                and (
                    closes
                    or previous[0] in line_end_punctuation
                    or (keep_words and is_word and in_word)
                )
            ):
                units[-1] += unit
            else:
                units.append(unit)
            # The comma in "真好,Starbucks" belongs to the Chinese text before it,
            # so the word after it is a unit of its own.
            in_word = is_word and (in_word or not closes)
            previous = unit
        return units

    def fitting_text_units(token):
        # Only a unit that is wider than a whole line is split by character, and
        # then a mark still stays with the character next to it if they fit.
        if not any(is_wide(unit) for unit in attached_text_units(token)):
            return attached_text_units(token)
        units = []
        for unit in unbroken_text_units(token):
            if get_text_size(unit)[0] <= max_width:
                units.append(unit)
                continue
            for part in unbroken_text_units(unit, keep_words=False):
                if get_text_size(part)[0] <= max_width:
                    units.append(part)
                else:
                    units.extend(attached_text_units(part))
        return units

    def split_long_token(token, line=""):
        # 当一个 token 本身就超宽时（常见于中文无空格长句，或英文超长单词），
        # 退化为字符级拆分。关键点是：检测到 candidate 超宽时，先提交上一个
        # 仍然合法的 current，再把当前字符放入下一行，不能把超宽字符塞回上一行。
        # `line` is the text before the token, which its first units can still join.
        lines = []
        current = line
        separator = " " if line else ""
        for unit in fitting_text_units(token):
            candidate = f"{current}{separator}{unit}"
            separator = ""
            candidate_width, _ = get_text_size(candidate)
            if candidate_width <= max_width or not current:
                current = candidate
                continue
            lines.append(current)
            current = unit
        if current:
            lines.append(current)
        return lines

    lines = []
    current = ""
    words = text.split(" ")
    for word in words:
        candidate = f"{current} {word}".strip() if current else word
        candidate_width, _ = get_text_size(candidate)
        if candidate_width <= max_width:
            current = candidate
            continue

        word_width, _ = get_text_size(word)
        # Chinese or Japanese text that is split anyway starts on the current
        # line: "AI 正在改变…" must not leave "AI" alone on a line.
        fills_line = word_width > max_width and any(is_wide(char) for char in word)
        if current and not fills_line:
            lines.append(current)
            current = ""

        if word_width <= max_width:
            current = word
        else:
            # 最后一段仍未占满整行，后续单词应继续尝试接在它后面，
            # 否则每个超长词之后都会多出一行。
            pieces = split_long_token(word, current)
            lines.extend(pieces[:-1])
            current = pieces[-1] if pieces else ""

    if current:
        lines.append(current)

    # 阿拉伯字母单词不能拆开（会破坏字母连写），不做下面的标点调整；泰文字母和韩文
    # 音节互不连写，仍需调整。
    keep_words = shaped and not subtitle_shaping.can_split_words(text)
    for index in range(1, 1 if keep_words else len(lines)):
        # 中文长句按字符拆分时，最后一个句号、逗号等闭合标点可能被单独
        # 放到下一行，导致字幕背景被异常撑高，视觉上像一个小点掉在正文
        # 下方。这里在不重新设计换行算法的前提下，把上一行最后一个字
        # 移到标点行前面，让标点跟随文字显示，兼容中英文常见闭合标点。
        if not lines[index] or lines[index][0] not in line_start_punctuation:
            continue
        if len(lines[index - 1]) <= 1:
            continue

        previous_units = attached_text_units(lines[index - 1])
        if any(is_wide(unit) for unit in previous_units):
            # 中文或日文行末的英文单词、数字要整体移动，不能只移走最后一个字母。
            previous_units = unbroken_text_units(lines[index - 1])
        if len(previous_units) <= 1:
            continue
        last_unit = previous_units[-1]
        candidate = f"{last_unit}{lines[index]}"
        candidate_width, _ = get_text_size(candidate)
        if candidate_width <= max_width:
            lines[index] = candidate
            lines[index - 1] = lines[index - 1][:-len(last_unit)]

    result = "\n".join(
        direction_mark + line.strip() for line in lines if line.strip()
    ).strip()
    # 高度以最终结果为准。原文本中的显式换行可能保留在某个 token 内，
    # 此时临时 lines 列表的长度不等于 MoviePy 实际渲染的行数。
    height = (result.count("\n") + 1) * line_height
    return result, height


def _hex_to_rgb(color: str) -> tuple[int, int, int]:
    # Match the Pillow color syntax accepted by subtitle preflight.
    # The background clip sets opacity separately from the color value.
    if isinstance(color, str):
        try:
            return ImageColor.getcolor(color, "RGB")
        except (ValueError, TypeError):
            pass
    return (0, 0, 0)


def _rounded_subtitle_background_clip(
    width: int,
    height: int,
    color: str,
    alpha: int = 140,
    radius: int = 16,
) -> ImageClip:
    # 新字幕背景仅在用户显式开启时使用：通过 RGBA 图片绘制圆角半透明底板，
    # 再交给 MoviePy 作为透明 ImageClip 参与合成。这样默认路径完全不变，
    # 同时可以低成本试验更柔和的字幕视觉效果。
    rgb = _hex_to_rgb(color)
    safe_alpha = max(0, min(255, int(alpha)))
    img = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    draw.rounded_rectangle(
        [0, 0, max(0, width - 1), max(0, height - 1)],
        radius=max(0, int(radius)),
        fill=(rgb[0], rgb[1], rgb[2], safe_alpha),
    )
    return ImageClip(np.array(img), transparent=True)


def _get_visible_center_position(
    text_clip: TextClip,
    container_width: int,
    container_height: int,
) -> tuple[int, int]:
    """
    按文字真实可见像素把 TextClip 放到背景容器中心。

    MoviePy 的 TextClip 会按字体行高和 baseline 创建透明画布。很多字体的
    可见字形并不在这个画布的几何中心，直接 `with_position("center")`
    会把整块透明画布居中，导致字幕看起来偏上或偏下。这里读取 TextClip
    的透明 mask，只根据实际有像素的 bbox 计算偏移，让用户看到的文字
    在字幕背景里视觉居中。
    """
    x = int(round((container_width - text_clip.w) / 2))
    y = int(round((container_height - text_clip.h) / 2))

    try:
        if text_clip.mask is None:
            return x, y

        mask_frame = text_clip.mask.get_frame(0)
        ys, _ = np.where(mask_frame > 0.01)
        if len(ys) == 0:
            return x, y

        visible_top = int(ys.min())
        visible_bottom = int(ys.max())
        visible_height = visible_bottom - visible_top + 1
        y = int(round((container_height - visible_height) / 2 - visible_top))
    except Exception as exc:
        logger.debug(f"failed to center subtitle text by visible mask: {str(exc)}")

    return x, y


def validate_subtitle_colors(params: VideoParams) -> None:
    """Reject colors Pillow cannot render, before generation services run."""
    if not params.subtitle_enabled:
        return
    colors = [("text_fore_color", params.text_fore_color)]
    # Rendering truncates the width to an integer; a zero-width stroke is unused.
    if int(params.stroke_width) > 0:
        colors.append(("stroke_color", params.stroke_color))
    if isinstance(params.text_background_color, str):
        colors.append(("text_background_color", params.text_background_color))
    for field, value in colors:
        if value is None:
            continue
        try:
            ImageColor.getcolor(value, "RGBA")
        except (ValueError, TypeError) as exc:
            raise ValueError(f"invalid subtitle color: {field}") from exc


def subtitle_colors_are_indistinguishable(params: VideoParams) -> bool:
    """判断字幕文字和背景是否同色，提醒用户可能无法看清字幕。"""
    if not params.subtitle_enabled or not params.text_background_color:
        return False

    def normalize_color(value):
        if isinstance(value, bool):
            return "#000000" if value else ""
        return str(value or "").strip().lower()

    text_color = normalize_color(params.text_fore_color)
    background_color = normalize_color(params.text_background_color)
    return bool(text_color and text_color == background_color)


# 项目自带、安装包里也有的拉丁字母后备字体，按顺序尝试。Be Vietnam Pro 没有罗马尼亚语
# Ș ș Ț ț 的单独字形，Pillow 带 Raqm 时才能用字母加下逗号组合出来；Charm 四个字形都有。
_LATIN_FALLBACK_FONT_NAMES = ("BeVietnamPro-Bold.ttf", "Charm-Regular.ttf")


@lru_cache(maxsize=64)
def _subtitle_font_supports_sample(font_path: str, sample: str) -> bool:
    """检查字体是否包含样本文字需要的字形，并缓存重复检查结果。"""
    try:
        font = ImageFont.truetype(font_path, 30)
        missing_mask = font.getmask("\U0010ffff")
        missing_signature = (
            missing_mask.size,
            missing_mask.getbbox(),
            bytes(missing_mask),
        )
        for char in sample:
            char_mask = font.getmask(char)
            char_signature = (
                char_mask.size,
                char_mask.getbbox(),
                bytes(char_mask),
            )
            if char_mask.getbbox() is None or char_signature == missing_signature:
                return False
        return True
    except Exception as e:
        # 字体探测失败不应阻止用户生成；保留日志供环境兼容问题排查。
        logger.warning(f"failed to inspect subtitle font glyphs: {font_path}, {e}")
        return True


def subtitle_font_supports_text(font_path: str, text: str) -> bool:
    """检查字体能否绘制文本中的字母和数字，忽略空白及标点符号。"""
    sample = "".join(
        dict.fromkeys(
            char
            for char in str(text or "")
            if unicodedata.category(char)[0] in {"L", "N"}
        )
    )[:64]
    if not sample:
        return True
    if subtitle_shaping.needs_shaping(sample, font_path):
        # 阿拉伯字母文本由 khatt 绘制，所选字体缺字时改用后备字体：
        # 判断实际用来绘制的字体能否画出全部字母和数字。
        return subtitle_shaping.supports_text(font_path, sample)
    return _subtitle_font_supports_sample(font_path, sample)


def _video_subtitle_font(font_path: str, subtitles) -> str:
    """为整条视频的字幕确定字体：所选字体缺字时，改用第一个能画全的自带拉丁字体。

    默认的黑体和雅黑缺少部分越南语、罗马尼亚语字母，会画成方框。阿拉伯文等文字由
    subtitle_shaping 另行处理，不参与判断；自带字体都画不全（如夹有中文）时不换。
    """
    letters = "".join(
        dict.fromkeys(
            char
            for char in unicodedata.normalize("NFC", "".join(subtitles))
            if unicodedata.category(char)[0] in {"L", "N"}
            and not subtitle_shaping.needs_shaping(char)
            and not "\u0e50" <= char <= "\u0e59"  # Charm 有泰文数字，但不能只因它们换字体
        )
    )
    if not letters or _subtitle_font_supports_sample(font_path, letters):
        return font_path
    for name in _LATIN_FALLBACK_FONT_NAMES:
        fallback = os.path.join(utils.font_dir(), name)
        if os.path.isfile(fallback) and _subtitle_font_supports_sample(
            fallback, letters
        ):
            logger.warning(
                f"subtitle font has no glyphs for some letters, using {name}: {font_path}"
            )
            return fallback
    return font_path


def generate_video(
    video_path: str,
    audio_path: str,
    subtitle_path: str,
    output_file: str,
    params: VideoParams,
    bgm_file_override: str | None = None,
) -> bool:
    """
    合成最终视频，并返回本次背景音乐处理是否成功。

    返回值只描述 BGM 处理状态：没有请求 BGM 或成功混合时返回 True；请求了
    BGM 但加载、特效或混合失败时返回 False。即使 BGM 失败仍会继续输出只有
    旁白的视频，让任务编排层决定是否向用户展示降级警告。
    """
    aspect = VideoAspect(params.video_aspect)
    video_width, video_height = aspect.to_resolution()

    logger.info(f"generating video: {video_width} x {video_height}")
    logger.info(f"  ① video: {video_path}")
    logger.info(f"  ② audio: {audio_path}")
    logger.info(f"  ③ subtitle: {subtitle_path}")
    logger.info(f"  ④ output: {output_file}")

    # https://github.com/harry0703/MoneyPrinterTurbo/issues/217
    # PermissionError: [WinError 32] The process cannot access the file because it is being used by another process: 'final-1.mp4.tempTEMP_MPY_wvf_snd.mp3'
    # write into the same directory as the output file
    output_dir = os.path.dirname(output_file)

    font_path = ""
    if params.subtitle_enabled:
        if not params.font_name:
            params.font_name = "STHeitiMedium.ttc"
        # API 入口虽已预检，WebUI、CLI 和内部调用仍可直接进入渲染层；
        # 始终以真实路径校验字体必须留在 resource/fonts，阻断绝对路径、
        # ../ 穿越及指向目录外的符号链接，再交给 PIL/MoviePy 打开。
        font_path = file_security.resolve_path_within_directory(
            utils.font_dir(), params.font_name
        )
        if os.name == "nt":
            font_path = font_path.replace("\\", "/")

        logger.info(f"  ⑤ font: {font_path}")

    def resolve_subtitle_background_color():
        # 兼容历史参数：API 里 `text_background_color` 既可能是布尔值，
        # 也可能是实际颜色字符串。统一在这里归一化，避免把 True/False
        # 直接传给 TextClip 后出现不可预期的渲染结果。
        if isinstance(params.text_background_color, bool):
            return "#000000" if params.text_background_color else None
        return params.text_background_color

    # 阿拉伯字母字幕使用的字体按整条视频的全部字幕一次确定（见字幕加载处），
    # 避免同一视频中逐条字幕在两种字体之间来回切换。
    shaped_font = font_path

    def create_text_clip(subtitle_item):
        params.font_size = int(params.font_size)
        params.stroke_width = int(params.stroke_width)
        phrase = subtitle_item[1]
        shaped = subtitle_shaping.needs_shaping(phrase, font_path)
        clip_font = (
            subtitle_shaping.cue_font(shaped_font, font_path, phrase)
            if shaped
            else font_path
        )
        clip_fallbacks = (
            subtitle_shaping.fallback_fonts(clip_font, font_path, text=phrase)
            if shaped
            else []
        )
        max_width = video_width * 0.9
        bg_color = resolve_subtitle_background_color()
        rounded_bg_enabled = bool(
            getattr(params, "rounded_subtitle_background", False) and bg_color
        )
        has_subtitle_background = bool(bg_color)
        # 圆角背景按文字真实宽度生成，左右留白应更克制；旧矩形背景仍保留
        # 较大的安全边距，避免历史配置中的长字幕贴边或被裁切。
        padding_ratio = 0.4 if rounded_bg_enabled else 0.6
        pad_x = int(params.font_size * padding_ratio) if has_subtitle_background else 0
        # 字幕背景需要给文字左右留出明确内边距。先从可用宽度中扣除
        # padding 再换行，避免长英文或大字号刚好撑满 90% 视频宽度后，
        # 文字贴到背景框边缘，看起来像被裁切。普通矩形背景和圆角背景
        # 都走这条逻辑；无背景字幕则保持原有最大宽度。
        text_max_width = max(1, int(max_width) - 2 * pad_x)
        wrapped_txt, txt_height = wrap_text(
            phrase,
            max_width=text_max_width,
            font=clip_font,
            fontsize=params.font_size,
            shaped=shaped,
            fallbacks=clip_fallbacks,
        )
        interline = int(params.font_size * 0.25)
        line_count = wrapped_txt.count("\n") + 1
        vertical_padding = int(params.font_size * 0.35)
        # Pillow/MoviePy 会把描边向字形上下两侧扩张，并把这部分计入每一行
        # 的行进高度。若只在整个字幕块外增加一次描边留白，粗描边多行文本
        # 仍会逐行累积误差。这里按实际行数计入双侧描边空间，默认细描边只
        # 增加少量高度，而“小字号 + 粗描边 + 多行”也能完整显示。
        stroke_padding = int(params.stroke_width * 2 * line_count)
        text_clip_margin_y = max(
            int(params.font_size * 0.3), int(params.stroke_width * 2)
        )
        # MoviePy 在 `method=label` 下会自动收缩文本框高度，遇到多行字幕、
        # 描边或背景色时，容易把最后一行的下半部分裁掉。这里显式传入
        # 一个更保守的高度，把行间距和额外上下留白一并算进去，保证字幕
        # 背景框与文字本身都能完整渲染出来。
        clip_h = int(
            txt_height
            + vertical_padding
            + (interline * line_count)
            + stroke_padding
        )
        # MoviePy sizes a canvas without a height by the visible ink, but draws the
        # baseline a full font ascent below the top. In a line without tall letters
        # ("we", "more") the ink then ends below the canvas and is cut off. Give the
        # text its full line height, from the top. The background is centered on the
        # visible ink, so the extra room does not move the text. khatt already sizes
        # its canvas to the ink it draws.
        background_canvas_height = None if shaped else clip_h
        background_margin_y = text_clip_margin_y if shaped else 0

        if rounded_bg_enabled:
            # 圆角背景需要贴合文字宽度，而不是沿用 90% 视频宽度。这里先用
            # PIL 测量最长一行文字，再加水平内边距，避免短字幕出现过宽底板。
            try:
                if shaped:
                    # 阿拉伯字母文本按整形后的字形和实际绘制字体测量。
                    text_w = max(
                        subtitle_shaping.text_width(
                            line, clip_font, params.font_size, clip_fallbacks
                        )
                        for line in wrapped_txt.split("\n")
                    )
                else:
                    font = ImageFont.truetype(font_path, params.font_size)
                    text_w = max(
                        int(font.getbbox(line)[2] - font.getbbox(line)[0])
                        for line in wrapped_txt.split("\n")
                    )
            except Exception as exc:
                logger.warning(
                    f"failed to measure subtitle text width, fallback to max width: {str(exc)}"
                )
                text_w = int(max_width)

            box_w = max(1, min(int(max_width), text_w + 2 * pad_x))
            radius = max(8, int(params.font_size * 0.4))
            text_clip = subtitle_shaping.text_clip(
                TextClip,
                shaped_font=shaped_font,
                text=wrapped_txt,
                font=font_path,
                font_size=params.font_size,
                color=params.text_fore_color,
                bg_color=None,
                stroke_color=params.stroke_color,
                stroke_width=params.stroke_width,
                interline=interline,
                size=(box_w, background_canvas_height),
                text_align="center",
                vertical_align="top",
                margin=(0, background_margin_y),
            )
            clip_h = max(clip_h, text_clip.h)
            bg_clip = _rounded_subtitle_background_clip(
                width=box_w,
                height=clip_h,
                color=bg_color,
                alpha=140,
                radius=radius,
            )
            text_position = _get_visible_center_position(text_clip, box_w, clip_h)
            _clip = CompositeVideoClip(
                [bg_clip, text_clip.with_position(text_position)],
                size=(box_w, clip_h),
            )
        elif bg_color:
            size = (
                int(max_width),
                clip_h,
            )
            text_clip = subtitle_shaping.text_clip(
                TextClip,
                shaped_font=shaped_font,
                text=wrapped_txt,
                font=font_path,
                font_size=params.font_size,
                color=params.text_fore_color,
                bg_color=None,
                stroke_color=params.stroke_color,
                stroke_width=params.stroke_width,
                interline=interline,
                size=(int(max_width), background_canvas_height),
                text_align="center",
                vertical_align="top",
                margin=(0, background_margin_y),
            )
            size = (size[0], max(size[1], text_clip.h))
            bg_clip = _rounded_subtitle_background_clip(
                width=size[0],
                height=size[1],
                color=bg_color,
                alpha=255,
                radius=0,
            )
            text_position = _get_visible_center_position(text_clip, size[0], size[1])
            _clip = CompositeVideoClip(
                [bg_clip, text_clip.with_position(text_position)],
                size=size,
            )
        else:
            # The outline and the swashes of some fonts reach past the measured line,
            # so a line as wide as max_width needs the side margins too. The canvas is
            # transparent and centered: its width does not move the text.
            size = (
                video_width,
                clip_h,
            )
            if shaped:
                # khatt 让画布容纳全部墨迹（例如高出字体上沿的古兰经停顿符号），
                # 按上面的公式固定高度可能把它们裁掉，所以先量出自然尺寸。逐字换行的
                # 泰文常常正好占满一行，加上描边会比画布略宽，宽度也按自然尺寸放宽。
                with subtitle_shaping.text_clip(
                    TextClip,
                    shaped_font=shaped_font,
                    text=wrapped_txt,
                    font=font_path,
                    font_size=params.font_size,
                    stroke_width=params.stroke_width,
                    interline=interline,
                    size=(None, None),
                    text_align="center",
                ) as natural:
                    size = (max(size[0], natural.w), max(size[1], natural.h))
            _clip = subtitle_shaping.text_clip(
                TextClip,
                shaped_font=shaped_font,
                text=wrapped_txt,
                font=font_path,
                font_size=params.font_size,
                color=params.text_fore_color,
                bg_color=None,
                stroke_color=params.stroke_color,
                stroke_width=params.stroke_width,
                interline=interline,
                size=size,
                text_align="center",
            )
        duration = subtitle_item[0][1] - subtitle_item[0][0]
        _clip = _clip.with_start(subtitle_item[0][0])
        _clip = _clip.with_end(subtitle_item[0][1])
        _clip = _clip.with_duration(duration)

        # 弹跳动画只在用户显式选择时启用；默认 none 完全沿用原字幕渲染路径。
        anim_type = getattr(params, "subtitle_animation", "none")
        if anim_type in ("pop_spring", "spring", "pop"):
            _clip = _apply_subtitle_spring_animation(_clip, duration)

        if params.subtitle_position == "bottom":
            _clip = _clip.with_position(("center", video_height * 0.95 - _clip.h))
        elif params.subtitle_position == "top":
            _clip = _clip.with_position(("center", video_height * 0.05))
        elif params.subtitle_position in ("two_thirds_bottom", "two_thirds", "2/3_bottom"):
            # 2/3 from the bottom = 1/3 from the top: y = (video_height - _clip.h) * (1/3)
            y_two_thirds = (video_height - _clip.h) / 3.0
            _clip = _clip.with_position(("center", y_two_thirds))
        elif params.subtitle_position == "custom":
            # Ensure the subtitle is fully within the screen bounds
            margin = 10  # Additional margin, in pixels
            max_y = video_height - _clip.h - margin
            min_y = margin
            custom_y = (video_height - _clip.h) * (params.custom_position / 100)
            custom_y = max(
                min_y, min(custom_y, max_y)
            )  # Constrain the y value within the valid range
            _clip = _clip.with_position(("center", custom_y))
        else:  # center
            _clip = _clip.with_position(("center", "center"))
        return _clip

    # MoviePy 的 CompositeAudioClip.close() 不会关闭子 AudioFileClip。这里用
    # ExitStack 显式持有所有原始文件 reader，确保成功、字幕异常、混音失败和
    # 视频写入失败等路径都能释放 FFmpeg 子进程，尤其避免 Windows 文件被占用。
    with ExitStack() as clip_stack:
        source_video_clip = clip_stack.enter_context(
            _open_video_clip_quietly(video_path)
        )
        voice_source_clip = clip_stack.enter_context(AudioFileClip(audio_path))
        video_clip = source_video_clip
        audio_clip = voice_source_clip.with_effects(
            [afx.MultiplyVolume(1.0 if params.voice_volume is None else params.voice_volume)]
        )

        def make_textclip(text):
            return subtitle_shaping.text_clip(
                TextClip,
                shaped_font=shaped_font,
                text=text,
                font=font_path,
                font_size=params.font_size,
            )

        subtitles = []
        if params.subtitle_enabled and subtitle_path and os.path.exists(subtitle_path):
            subtitles = moviepy_subtitles(subtitle_path)
            if not subtitles:
                logger.warning("No readable subtitle cues; rendering without captions")

        if subtitles:
            font_path = _video_subtitle_font(
                font_path, (text for _, text in subtitles)
            )
            shaped_font = subtitle_shaping.video_font(
                font_path, (text for _, text in subtitles)
            )
            sub = clip_stack.enter_context(
                SubtitlesClip(
                    subtitles=subtitles,
                    encoding="utf-8",
                    make_textclip=make_textclip,
                )
            )
            text_clips = []
            for item in sub.subtitles:
                clip = create_text_clip(subtitle_item=item)
                text_clips.append(clip)
            # An opaque background keeps MoviePy from building a full-size mask
            # composite, which the writer pipes to FFmpeg as an alpha channel
            # that H.264 drops. The video covers the whole canvas, so the
            # rendered frames are the same. Each subtitle is blended only
            # inside its own box instead of over the whole frame.
            video_clip = video_effects.OpaqueCompositeVideoClip(
                [video_clip, *text_clips]
            )
            # MoviePy uses the latest end across layers. A late cue must not append
            # black frames or extend the music loop beyond the footage.
            if video_clip.duration > source_video_clip.duration:
                video_clip = video_clip.with_duration(source_video_clip.duration)
            clip_stack.callback(video_clip.close)

        bgm_enabled = bgm_service.should_use_bgm(
            params.bgm_type, params.bgm_volume
        )
        if not bgm_enabled and params.bgm_type:
            # 所有 BGM 来源共用这一条短路规则。音量不大于 0 时不能解析随机或
            # 自定义文件，也不能加载提供商返回的文件，避免无意义的 IO 和混音。
            logger.info(
                f"skipping background music because volume is not positive: "
                f"type={params.bgm_type}, volume={params.bgm_volume}"
            )

        # 提供商配乐可由任务编排层直接传入对应文件。None 表示沿用随机/自定义
        # BGM 解析，空字符串明确禁用本条 BGM；但任何来源都必须先通过通用音量规则。
        bgm_file = ""
        if bgm_enabled:
            bgm_file = (
                bgm_file_override
                if bgm_file_override is not None
                else get_bgm_file(
                    bgm_type=params.bgm_type,
                    bgm_file=params.bgm_file,
                )
            )
        bgm_mix_succeeded = True
        if bgm_file:
            try:
                bgm_source_file = bgm_file
                decoded_duration = 0.0
                bgm_effects = [afx.MultiplyVolume(params.bgm_volume)]
                # 服务内解析的随机/自定义音乐可能比成片短，需要循环铺满；任务层
                # 通过 override 传入的文件表示提供商已经完成时长适配。这里依据
                # 文件来源决定是否循环，避免今后每增加一个提供商都修改名称白名单。
                if bgm_file_override is None:
                    # AudioLoop repeats the music by its length, so an estimated
                    # length leaves gaps. The stack removes the folder after it
                    # has closed the clip, which Windows needs.
                    bgm_temp_dir = clip_stack.enter_context(
                        tempfile.TemporaryDirectory(
                            prefix=".bgm-decoded-",
                            dir=_get_temp_audio_dir(output_dir),
                            ignore_cleanup_errors=True,
                        )
                    )
                    decoded_duration = voice.get_decoded_audio_duration(bgm_file)
                    bgm_source_file = voice.ensure_stored_duration(
                        bgm_file,
                        os.path.join(bgm_temp_dir, "bgm.wav"),
                        decoded_duration=decoded_duration,
                    )
                    bgm_effects.append(afx.AudioLoop(duration=video_clip.duration))
                # Fade the complete playback timeline, not each source loop.
                bgm_effects.append(afx.AudioFadeOut(3))
                bgm_source_clip = clip_stack.enter_context(
                    AudioFileClip(bgm_source_file)
                )
                # A valid MP3 header can include encoder padding. Repeating
                # that duration leaves a silent gap after every decoded pass.
                if 0 < decoded_duration < bgm_source_clip.duration:
                    bgm_source_clip = bgm_source_clip.with_duration(decoded_duration)
                bgm_clip = bgm_source_clip.with_effects(bgm_effects)
                audio_clip = CompositeAudioClip([audio_clip, bgm_clip])
            except Exception:
                bgm_mix_succeeded = False
                # 记录完整堆栈和稳定上下文，便于区分文件解码、MoviePy 特效和
                # CompositeAudioClip 失败；文件内容与 API Key 不会进入日志。
                logger.exception(
                    f"failed to mix background music: type={params.bgm_type}, "
                    f"file={bgm_file}"
                )

        final_video_clip = video_clip.with_audio(audio_clip)
        clip_stack.callback(final_video_clip.close)
        # 显式沿用输入音频的采样率；如果取不到，再回退 MoviePy 默认的 44100Hz。
        # 这样可以减少不同环境，尤其 Docker 中再次重采样带来的音质波动。
        output_audio_fps = int(getattr(audio_clip, "fps", 0) or 44100)
        with _stage_heartbeat("final video render"):
            _write_videofile_with_codec_fallback(
                final_video_clip,
                output_file=output_file,
                codec=_get_configured_video_codec(),
                atomic_output=True,
                audio_codec=audio_codec,
                audio_fps=output_audio_fps,
                audio_bitrate=audio_bitrate,
                temp_audiofile_path=_get_temp_audio_dir(output_dir),
                threads=params.n_threads or 2,
                logger=None,
                fps=fps,
            )
        return bgm_mix_succeeded


# 放大模式的渲染方式已改为亚像素插值，输出像素与旧版本不同。文件名带上这个
# 标记，避免复用旧版本按整数尺寸缩放、带抖动的缓存片段。
_ZOOM_CACHE_TAG = "-smooth"


def is_image_render_intermediate(filename: str) -> bool:
    """Recognize the copies and clips written beside local source files."""
    digest, _, suffix = filename.partition(".")
    if not re.fullmatch(r"[0-9a-f]{64}", digest):
        return False
    if suffix in ("sanitized.png", _VIDEO_COPY_SUFFIX):
        return True

    motion_and_size, _, duration = suffix.rpartition("-")
    if not re.fullmatch(r"[0-9a-f]{16}\.mp4", duration):
        return False
    if motion_and_size == ImageMotion.zoom.value:
        # Before smooth zoom, clips had no motion tag or output size.
        return True
    return re.fullmatch(
        rf"(?:{ImageMotion.static.value}|{ImageMotion.zoom.value}{re.escape(_ZOOM_CACHE_TAG)})"
        r"(?:-[1-9][0-9]*x[1-9][0-9]*)?",
        motion_and_size,
    ) is not None


def _image_on_black(clip) -> Image.Image:
    # The clip is shown on black. Scaling the colors and the mask separately
    # would mix the colors stored under transparent pixels into the edges.
    image = Image.fromarray(np.asarray(clip.get_frame(0)).astype("uint8"))
    if clip.mask is None:
        return image
    mask = Image.fromarray((clip.mask.get_frame(0) * 255).astype("uint8"))
    opaque = Image.new("RGB", image.size)
    opaque.paste(image, mask=mask)
    return opaque


def _smooth_zoom_clip(clip, zoom_amount: float):
    """
    以亚像素精度生成缓慢放大的片段，画布尺寸保持不变。

    旧实现 `clip.resized(lambda t: ...)` 每帧把图片缩放到整数尺寸，再按整数
    偏移居中裁切。放大速度很慢时（每秒约 3%），相邻帧的尺寸要么不变、要么
    跳 1px，中心偏移也随取整来回摆动，成片里表现为画面抖动/顿挫，放大到
    1080x1920 后更明显。

    这里固定输出尺寸，每帧以图片中心为原点做仿射变换（BICUBIC 插值），
    缩放比例随时间连续变化。构图与旧实现一致：从原图开始，以中心为基准
    放大并裁掉超出画布的部分。带透明通道的图片先合成到黑色画布上。
    """
    base = _image_on_black(clip)
    width, height = base.size
    center_x, center_y = width / 2.0, height / 2.0
    duration = clip.duration or 1.0

    def draw(t):
        progress = min(max(t, 0.0), duration) / duration
        scale = 1.0 + zoom_amount * progress
        # 输出像素 (x, y) 取自原图 (cx + (x - cx) / s, cy + (y - cy) / s)。
        coefficients = (
            1 / scale, 0, center_x - center_x / scale,
            0, 1 / scale, center_y - center_y / scale,
        )
        frame = base.transform(
            (width, height), Image.Transform.AFFINE, coefficients, resample=Image.Resampling.BICUBIC
        )
        return np.asarray(frame)

    return VideoClip(draw, duration=clip.duration).with_position("center")


def _image_size_in_video(
    image_size: tuple[int, int], video_aspect: VideoAspect, video_fit_mode: VideoFitMode
) -> tuple[int, int] | None:
    """
    Return the size at which the video shows an image that is larger than the video.

    combine_videos() scales and crops every clip to the video. Frames with more pixels
    than that only take longer to draw, encode and decode: a photo from a phone has 12
    megapixels, a 1080x1920 video has 2. Returns None for an image that fits into the
    video, which is rendered at its own size.
    """
    width, height = image_size
    canvas_width, canvas_height = VideoAspect(video_aspect).to_resolution()
    if width <= canvas_width and height <= canvas_height:
        return None
    if VideoFitMode(video_fit_mode) == VideoFitMode.cover:
        return canvas_width, canvas_height
    scale = min(canvas_width / width, canvas_height / height)
    # Even sides, so that the clip can be encoded as yuv420p.
    return 2 * round(width * scale / 2), 2 * round(height * scale / 2)


def _image_clip_at_size(clip, size: tuple[int, int], zoom_amount: float):
    """
    Return a clip of the given size, filled with the image from its center outwards.

    Each frame is resized once, straight from the image, with the filter that MoviePy
    uses to scale clips. The affine transform of _smooth_zoom_clip() has no such filter
    and would alias when it scales down. The box of resize() may start and end between
    two pixels, so the zoom is as smooth as there.
    """
    image = _image_on_black(clip)
    width, height = image.size
    shown_width = min(width, height * size[0] / size[1])
    shown_height = min(height, width * size[1] / size[0])
    duration = clip.duration or 1.0

    def draw(t):
        progress = min(max(t, 0.0), duration) / duration
        scale = 1.0 + zoom_amount * progress
        left = (width - shown_width / scale) / 2
        top = (height - shown_height / scale) / 2
        box = (left, top, width - left, height - top)
        return np.asarray(image.resize(size, Image.LANCZOS, box=box))

    if zoom_amount:
        sized = VideoClip(draw, duration=clip.duration)
    else:
        sized = ImageClip(draw(0), duration=clip.duration)
    return sized.with_position("center")


def image_source_duration(clip_duration: float, clip_speed: float) -> float:
    """
    Return how many seconds of footage to render from a still image.

    combine_videos() cuts ``clip_duration * clip_speed`` seconds from every source.
    Rendering only ``clip_duration`` seconds would show an image at 2x for half of
    the selected clip duration. Round up to a whole frame so that the encoder does
    not drop the last one. Slower speeds already have enough footage.
    """
    speed = utils.normalize_clip_speed(clip_speed)
    if speed <= 1.0:
        return clip_duration
    return math.ceil(round(clip_duration * speed * fps, 6)) / fps


def render_image_zoom_video(
    image_path: str,
    clip_duration: int = 5,
    image_motion: ImageMotion = ImageMotion.zoom,
    video_aspect: VideoAspect | None = None,
    video_fit_mode: VideoFitMode = VideoFitMode.cover,
) -> str:
    """
    将单张图片渲染为静止或缓慢放大的 mp4 片段，返回输出文件路径。

    local 素材预处理和 OpenAI 兼容文生图素材共用这段"图片 → 片段"渲染
    逻辑：默认保留每秒约 3% 的动态放大，静止模式只固定播放时长。
    此设置与片段转场独立。渲染异常由调用方按各自素材源的失败约定处理。

    传入 video_aspect 时，比成片大的图片按它在成片中的尺寸渲染；不传时始终按
    图片原始尺寸渲染。
    """
    motion = ImageMotion(image_motion)
    zoom_amount = clip_duration * 0.03 if motion == ImageMotion.zoom else 0.0
    clip, _ = _open_image_clip_with_fallback(image_path)
    clip = clip.with_duration(clip_duration).with_position("center")
    size = None
    if video_aspect is not None:
        size = _image_size_in_video(clip.size, video_aspect, video_fit_mode)
    temp_path = ""
    try:
        # 放大模式以亚像素精度逐帧放大，静止模式保留原始构图及透明背景处理。
        if size:
            image_clip = _image_clip_at_size(clip, size, zoom_amount)
        elif motion == ImageMotion.zoom:
            image_clip = _smooth_zoom_clip(clip, zoom_amount)
        else:
            image_clip = clip

        # Optionally, create a composite video clip containing the zoomed clip.
        # This is useful if you want to add other elements to the video.
        final_clip = CompositeVideoClip([image_clip], bg_color=(0, 0, 0))
        try:
            # The duration and the size change the rendered content, so they must
            # be part of the output identity. Different tasks may render the same
            # image concurrently; only publish a complete MP4 after MoviePy closes it.
            source_digest = hashlib.sha256(os.fsencode(os.path.abspath(image_path)))
            source_frame = clip.get_frame(0)
            source_digest.update(str(source_frame.shape).encode())
            source_digest.update(source_frame.tobytes())
            if clip.mask is not None:
                source_digest.update(clip.mask.get_frame(0).tobytes())
            source_identity = source_digest.hexdigest()
            duration_identity = hashlib.sha256(str(clip_duration).encode()).hexdigest()[:16]
            motion_tag = _ZOOM_CACHE_TAG if motion == ImageMotion.zoom else ""
            size_tag = f"-{size[0]}x{size[1]}" if size else ""
            video_file = os.path.join(
                os.path.dirname(image_path),
                f"{source_identity}.{motion.value}{motion_tag}{size_tag}-{duration_identity}.mp4",
            )
            descriptor, temp_path = tempfile.mkstemp(
                prefix=".image-zoom-",
                suffix=".mp4",
                dir=os.path.dirname(os.path.abspath(video_file)),
            )
            os.close(descriptor)
            ffmpeg_params = [*_BT709_FFMPEG_PARAMS]
            if size:
                # combine_videos() encodes these frames once more. They are not scaled
                # down any further, which would hide the losses of this first pass.
                ffmpeg_params += ["-crf", "18"]
            final_clip.write_videofile(
                temp_path, fps=30, logger=None, ffmpeg_params=ffmpeg_params
            )
        finally:
            close_clip(final_clip)
        os.replace(temp_path, video_file)
        temp_path = ""
        return video_file
    finally:
        close_clip(clip)
        if temp_path:
            delete_files(temp_path)


def preprocess_video(
    materials: List[MaterialInfo],
    clip_duration=4,
    image_motion: ImageMotion = ImageMotion.zoom,
    video_aspect: VideoAspect | None = None,
    video_fit_mode: VideoFitMode = VideoFitMode.cover,
    clip_speed: float = 1.0,
):
    # WebUI 在某些二次生成场景下可能传入空素材列表，这里直接返回空结果，避免抛出 NoneType 异常。
    if not materials:
        return []

    # 仅返回通过预处理校验的素材，避免低分辨率图片继续进入后续的视频合成流程。
    valid_materials = []
    local_videos_dir = utils.storage_dir("local_videos", create=True)

    for material in materials:
        if not material.url:
            continue

        try:
            material_source_path = file_security.resolve_path_within_directory(
                local_videos_dir, material.url
            )
        except ValueError as exc:
            # local video_source 的素材路径来自 API 参数，必须限制在专用素材目录。
            # 允许用户传文件名，也兼容历史返回的绝对路径，但不允许逃逸到系统
            # 其他目录，避免任意文件读取或通过 MoviePy 探测本地敏感文件。
            logger.warning(
                f"skip unsafe local material: {material.url}, "
                f"local_videos_dir: {local_videos_dir}, error: {str(exc)}"
            )
            continue

        ext = utils.parse_extension(material_source_path)
        is_image = ext in const.FILE_TYPE_IMAGES
        try:
            # 图片素材直接按图片方式读取，避免先走 VideoFileClip 误判后触发不稳定的回退分支。
            if is_image:
                clip, material_source_path = _open_image_clip_with_fallback(
                    material_source_path
                )
            else:
                clip, material_source_path = _open_video_clip_with_fallback(
                    material_source_path
                )
        except Exception:
            # 非标准扩展名或探测失败时再回退到图片模式，兼容历史上直接传本地图片路径的情况。
            try:
                clip, material_source_path = _open_image_clip_with_fallback(
                    material_source_path
                )
                # The successful decoder determines the material kind, even
                # when the uploaded filename has a video or unknown suffix.
                is_image = True
            except Exception as exc:
                logger.warning(
                    f"skip unreadable local material: {material.url}, error: {str(exc)}"
                )
                continue
        try:
            width = clip.size[0]
            height = clip.size[1]
            if not is_material_resolution_acceptable(width, height):
                logger.warning(
                    f"low resolution material: {width}x{height}, minimum "
                    f"{_MIN_MATERIAL_DIMENSION}x{_MIN_MATERIAL_DIMENSION} required "
                    f"(tolerance {_MIN_DIMENSION_TOLERANCE}px)"
                )
                # 探测到低分辨率素材后立即关闭资源，并且不要把该素材返回给后续流程。
                close_clip(clip)
                continue

            if is_image:
                logger.info(f"processing image: {material_source_path}")
                # 探测尺寸时已经打开过一次素材，这里先释放探测句柄，再渲染
                # 用于导出的图片片段。
                close_clip(clip)
                video_file = render_image_zoom_video(
                    material_source_path,
                    image_source_duration(clip_duration, clip_speed),
                    image_motion=image_motion,
                    video_aspect=video_aspect,
                    video_fit_mode=video_fit_mode,
                )
                material.url = video_file
                logger.success(f"image processed: {video_file}")
            else:
                # 普通视频素材只需要读取尺寸做校验，校验完成后立即释放句柄即可。
                close_clip(clip)
                # Update url to the resolved absolute path so that downstream
                # stages (combine_videos) can open the file without re-resolving.
                material.url = material_source_path
        except Exception:
            close_clip(clip)
            raise

        valid_materials.append(material)

    return valid_materials
