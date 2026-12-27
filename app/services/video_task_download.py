"""下载异步视频任务的结果，并在完整验证后原子落盘。"""

import hashlib
import math
import tempfile
import time
from pathlib import Path
from urllib.parse import urljoin, urlsplit

import requests
from loguru import logger

from app.providers.material.common import _matches_video_aspect
from app.services import generation_progress, material_upload

MAX_DOWNLOAD_BYTES = 512 * 1024 * 1024
DOWNLOAD_ATTEMPTS = 3
RETRY_BASE_SECONDS = 1.0
_TRANSIENT_STATUSES = {408, 429, 500, 502, 503, 504}


class VideoAspectMismatch(ValueError):
    """已生成的视频方向与所请求的方向不一致。"""


def download_content(request, *, provider, task_id, url, headers, output_dir, expected_aspect=None):
    """下载已付费生成的视频。网络抖动时只重试下载，不重新下单。"""
    for attempt in range(1, DOWNLOAD_ATTEMPTS + 1):
        try:
            return _download_once(
                request, provider=provider, task_id=task_id,
                url=url, headers=headers, output_dir=output_dir, expected_aspect=expected_aspect,
            )
        except requests.RequestException as exc:
            if attempt == DOWNLOAD_ATTEMPTS:
                raise
            # 异常文本可能包含签名地址，日志只记录类型。
            logger.warning(
                f"paid video download interrupted, retrying: provider={provider}, "
                f"attempt={attempt}/{DOWNLOAD_ATTEMPTS}, error={type(exc).__name__}"
            )
            time.sleep(RETRY_BASE_SECONDS * attempt)


def _download_once(request, *, provider, task_id, url, headers, output_dir, expected_aspect):
    """仅向原始 content 端点发送 Key；重定向到对象存储后不携带凭据。"""
    generation_progress.downloading()
    response = None
    staged = None
    try:
        for hop in range(6):
            response = request(
                "GET",
                url,
                headers=headers if hop == 0 else {},
                timeout=(30, 120),
                stream=True,
            )
            if response.status_code not in {301, 302, 303, 307, 308}:
                break
            location = response.headers.get("Location")
            if not location:
                raise ValueError("Video download redirect is missing its location")
            next_url = urljoin(url, location)
            response.close()
            response = None
            parts = urlsplit(next_url)
            if parts.scheme != "https" or not parts.hostname or parts.username or parts.password:
                raise ValueError("Video download redirected to an invalid URL")
            url = next_url
        else:
            raise ValueError("Too many video download redirects")
        if response.status_code in _TRANSIENT_STATUSES:
            raise requests.HTTPError(f"Video download failed: HTTP {response.status_code}")
        if response.status_code != 200:
            raise ValueError(f"Video download failed: HTTP {response.status_code}")
        Path(output_dir).mkdir(parents=True, exist_ok=True)
        name = hashlib.sha256(task_id.encode()).hexdigest()[:24] + ".mp4"
        destination = Path(output_dir) / f"{provider}-{name}"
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
                generation_progress.downloading(count)
            if count == 0:
                raise ValueError("Video download is empty")
        # 复用素材验证：拒绝错误页、播放列表和仅有文件头的截断视频，
        # 完整解码成功后才将原子落盘的文件交给后续素材编排。
        generation_progress.verifying()
        material_upload._validate_video(str(staged))
        from moviepy import VideoFileClip

        with VideoFileClip(str(staged)) as clip:
            duration = float(clip.duration)
            width, height = clip.size
            if not math.isfinite(duration) or duration < 1:
                raise ValueError("Generated video is shorter than one second")
            # 编码对齐会使实际宽高比略有偏差，仅按横屏、竖屏和方形判断。
            if expected_aspect is not None and not _matches_video_aspect(width, height, expected_aspect):
                raise VideoAspectMismatch("Generated video has an unexpected aspect")
        staged.replace(destination)
        return destination, duration, width, height
    finally:
        if response is not None:
            response.close()
        if staged is not None:
            staged.unlink(missing_ok=True)
