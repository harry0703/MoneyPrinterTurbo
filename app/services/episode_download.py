"""Download episodes (playlist/channel entries) via yt-dlp into local material storage.

The WebUI lists episodes from a playlist or channel URL, lets the user pick
which ones to fetch, and downloads them under `storage/local_videos/episodes/`
so they can be used as local video materials for generation.
"""

import os
import re
from typing import Any, Dict, List, Optional

import yt_dlp
from loguru import logger

from app.utils import utils

EPISODES_SUBDIR = os.path.join("episodes")


class EpisodeDownloadError(Exception):
    pass


def episodes_dir() -> str:
    return utils.storage_dir(os.path.join("local_videos", EPISODES_SUBDIR), create=True)


def _safe_filename_stem(video_id: str, title: str) -> str:
    stem = re.sub(r"[^\w\-. ]+", "_", (title or "").strip())[:80].strip() or "episode"
    return f"{stem}__{video_id}"


def _flat_extractor_options() -> Dict[str, Any]:
    return {
        "extract_flat": "in_playlist",
        "skip_download": True,
        "quiet": True,
        "no_warnings": True,
        "noplaylist": False,
    }


def list_episodes(url: str) -> List[Dict[str, Any]]:
    """Return playlist/channel entries as [{id, title, url, duration}]."""
    if not url or not url.strip():
        raise EpisodeDownloadError("Empty episode list URL")

    try:
        with yt_dlp.YoutubeDL(_flat_extractor_options()) as ydl:
            info = ydl.extract_info(url.strip(), download=False)
    except yt_dlp.utils.DownloadError as exc:
        raise EpisodeDownloadError(f"Failed to list episodes: {exc}") from exc

    if info is None:
        raise EpisodeDownloadError("No episode information returned")

    entries = info.get("entries") if info.get("entries") is not None else [info]
    episodes = []
    for entry in entries or []:
        if not entry:
            continue
        video_id = str(entry.get("id") or "").strip()
        if not video_id:
            continue
        episodes.append(
            {
                "id": video_id,
                "title": str(entry.get("title") or video_id),
                "url": str(entry.get("url") or entry.get("webpage_url") or video_id),
                "duration": entry.get("duration"),
            }
        )

    if not episodes:
        raise EpisodeDownloadError("No episodes found for this URL")
    return episodes


def download_episodes(url: str, episode_ids: List[str]) -> List[str]:
    """Download the selected episodes and return their local file paths."""
    if not episode_ids:
        raise EpisodeDownloadError("No episodes selected for download")

    episodes = list_episodes(url)
    by_id = {episode["id"]: episode for episode in episodes}

    target_dir = episodes_dir()
    downloaded: List[str] = []
    for episode_id in episode_ids:
        episode = by_id.get(episode_id)
        if episode is None:
            logger.warning(f"episode {episode_id} not found in listing, skipping")
            continue

        filename = os.path.join(
            target_dir, _safe_filename_stem(episode["id"], episode["title"]) + ".%(ext)s"
        )
        ydl_opts = {
            "outtmpl": filename,
            "format": "bestvideo[ext=mp4]+bestaudio[ext=m4a]/best[ext=mp4]/best",
            "merge_output_format": "mp4",
            "quiet": True,
            "no_warnings": True,
            "noplaylist": True,
        }
        try:
            with yt_dlp.YoutubeDL(ydl_opts) as ydl:
                info = ydl.extract_info(episode["url"], download=True)
                requested_downloads = info.get("requested_downloads") or []
                file_path: Optional[str] = None
                for item in requested_downloads:
                    candidate = item.get("filepath")
                    if candidate and os.path.exists(candidate):
                        file_path = candidate
                        break
                if not file_path:
                    # Fall back to the prepared filename pattern resolution.
                    prepared = ydl.prepare_filename(info)
                    base = os.path.splitext(prepared)[0]
                    for ext in ("mp4", "mkv", "webm", "mov"):
                        candidate = f"{base}.{ext}"
                        if os.path.exists(candidate):
                            file_path = candidate
                            break
        except yt_dlp.utils.DownloadError as exc:
            raise EpisodeDownloadError(f"Failed to download episode {episode['id']}: {exc}") from exc

        if not file_path or not os.path.exists(file_path):
            raise EpisodeDownloadError(f"Downloaded file missing for episode {episode['id']}")

        logger.info(f"episode downloaded: {file_path}")
        downloaded.append(file_path)

    if not downloaded:
        raise EpisodeDownloadError("No episodes were downloaded")
    return downloaded
