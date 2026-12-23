"""下载异步视频任务的结果，并在完整验证后原子落盘。"""

import hashlib
import math
import tempfile
from pathlib import Path
from urllib.parse import urljoin, urlsplit

from app.services import generation_progress, material_upload

MAX_DOWNLOAD_BYTES = 512 * 1024 * 1024


def download_content(request, *, provider, task_id, url, headers, output_dir):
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
        staged.replace(destination)
        return destination, duration, width, height
    finally:
        if response is not None:
            response.close()
        if staged is not None:
            staged.unlink(missing_ok=True)
