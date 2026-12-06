"""Wikimedia Commons zero-key copyright-safe stock media provider."""

from __future__ import annotations

import math
import os
import re
import tempfile
from pathlib import Path
from typing import Any, List
from urllib.parse import urlencode, urlsplit, urlunsplit

import requests
from loguru import logger
from PIL import Image, UnidentifiedImageError

from app.config import config
from app.models.schema import MaterialInfo, VideoAspect
from app.utils import utils
from app.utils.request_logging import trace_http_call

WIKIMEDIA_API_URL = "https://commons.wikimedia.org/w/api.php"
WIKIMEDIA_USER_AGENT = (
    "MoneyPrinterTurbo/1.0 (https://github.com/harry0703/MoneyPrinterTurbo)"
)
SUPPORTED_VIDEO_MIMES = frozenset({"video/webm", "video/mp4"})
SUPPORTED_IMAGE_MIMES = frozenset({"image/jpeg", "image/png", "image/webp"})
MAX_IMAGE_DOWNLOAD_BYTES = 30 * 1024 * 1024

_HTML_TAG_RE = re.compile(r"<[^>]+>")
_RESTRICTED_LICENSE_RE = re.compile(
    r"(non[- ]?commercial|no[- ]?derivatives|fair use|all rights reserved|share[- ]?alike|attribution|cc[- ]by|\bby-sa\b|\bnc\b|\bnd\b)",
    re.IGNORECASE,
)
_ATTRIBUTION_FREE_LICENSE_RE = re.compile(
    r"(public domain|\bpd(?:-[a-z0-9]+)*\b|cc0|no(?: known copyright)? restrictions|no restrictions)",
    re.IGNORECASE,
)


def request_headers() -> dict[str, str]:
    """Return HTTP headers compliant with Wikimedia Commons User-Agent policy."""
    return {"User-Agent": WIKIMEDIA_USER_AGENT}


def _strip_html(value: Any) -> str:
    if not isinstance(value, str):
        return ""
    return _HTML_TAG_RE.sub("", value).strip()


def _safe_public_url(value: Any) -> str | None:
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        parsed = urlsplit(value.strip())
    except ValueError:
        return None
    if (
        parsed.scheme not in {"http", "https"}
        or not parsed.hostname
        or parsed.username is not None
        or parsed.password is not None
    ):
        return None
    return urlunsplit((parsed.scheme, parsed.netloc, parsed.path, "", ""))


def _redact_proxy_credentials(message: str) -> str:
    safe_message = str(message)
    for proxy_url in (config.proxy or {}).values():
        secret = str(proxy_url or "")
        if secret:
            safe_message = safe_message.replace(secret, "***")
    return safe_message


def is_attribution_free_license(extmetadata: Any) -> tuple[bool, str]:
    """Verify Wikimedia Commons metadata is Public Domain or CC0 (no attribution required)."""
    if not isinstance(extmetadata, dict):
        return False, "unknown"

    license_short = _strip_html(
        (extmetadata.get("LicenseShortName") or {}).get("value")
    )
    license_code = _strip_html((extmetadata.get("License") or {}).get("value"))
    usage_terms = _strip_html((extmetadata.get("UsageTerms") or {}).get("value"))
    copyrighted = _strip_html(
        (extmetadata.get("Copyrighted") or {}).get("value")
    ).lower()

    label = license_short or license_code or usage_terms or "unknown"
    combined = " ".join(part for part in (license_short, license_code, usage_terms) if part)
    if not combined:
        return False, label

    if _RESTRICTED_LICENSE_RE.search(combined):
        return False, label

    if _ATTRIBUTION_FREE_LICENSE_RE.search(combined):
        return True, label

    if copyrighted == "true":
        return False, label

    return False, label


def _matches_aspect(width: int, height: int, aspect: VideoAspect) -> bool:
    if width <= 0 or height <= 0:
        return False
    if aspect == VideoAspect.portrait:
        return height > width
    if aspect == VideoAspect.landscape:
        return width > height
    return width == height


def _query_commons(
    search_term: str,
    file_type: str,
    *,
    limit: int = 20,
    thumb_width: int = 1920,
    verify: bool = True,
) -> list[dict[str, Any]]:
    term = str(search_term or "").strip()
    if not term:
        return []

    params = {
        "action": "query",
        "generator": "search",
        "gsrsearch": f"filetype:{file_type} {term}",
        "gsrnamespace": 6,
        "gsrlimit": limit,
        "prop": "imageinfo",
        "iiprop": "url|size|mime|mediatype|extmetadata",
        "iiurlwidth": thumb_width,
        "format": "json",
    }
    query_url = f"{WIKIMEDIA_API_URL}?{urlencode(params)}"
    try:
        response = trace_http_call(
            "GET",
            requests.get,
            query_url,
            headers=request_headers(),
            proxies=config.proxy,
            verify=verify,
            timeout=(30, 60),
        )
        status_code = int(getattr(response, "status_code", 200))
        if status_code == 429:
            logger.error("wikimedia commons API rate limit exceeded: status=429")
            return []
        if status_code >= 400:
            logger.error(f"wikimedia commons search failed: status={status_code}")
            return []
        body = response.json()
    except ValueError:
        logger.error("wikimedia commons returned non-JSON response")
        return []
    except Exception as exc:
        logger.error(
            "wikimedia commons search failed: "
            f"error={type(exc).__name__}, detail={_redact_proxy_credentials(exc)}"
        )
        return []

    if not isinstance(body, dict):
        return []
    pages = (body.get("query") or {}).get("pages")
    if isinstance(pages, dict):
        items = [page for page in pages.values() if isinstance(page, dict)]
    elif isinstance(pages, list):
        items = [page for page in pages if isinstance(page, dict)]
    else:
        return []

    items.sort(key=lambda page: int(page.get("index", 0) or 0))
    return items


def _build_source_info(
    page: dict[str, Any],
    info: dict[str, Any],
    search_term: str,
    license_name: str,
    width: int,
    height: int,
    mime: str,
) -> dict[str, Any]:
    extmetadata = info.get("extmetadata") or {}
    artist = _strip_html((extmetadata.get("Artist") or {}).get("value"))
    asset_id = page.get("pageid") or page.get("title") or ""
    source_info: dict[str, Any] = {
        "provider": "wikimedia",
        "search_term": search_term,
        "asset_id": str(asset_id),
        "source_page": _safe_public_url(info.get("descriptionurl")),
        "license": license_name,
        "rendition": {
            "id": mime,
            "width": width,
            "height": height,
        },
    }
    if artist:
        source_info["creator"] = {"name": artist}
    return source_info


def _filter_video_pages(
    pages: list[dict[str, Any]],
    search_term: str,
    minimum_duration: int,
    aspect: VideoAspect,
) -> List[MaterialInfo]:
    items: List[MaterialInfo] = []
    for page in pages:
        imageinfo = page.get("imageinfo")
        if not isinstance(imageinfo, list) or not imageinfo or not isinstance(imageinfo[0], dict):
            continue
        info = imageinfo[0]
        if str(info.get("mediatype") or "").upper() != "VIDEO":
            continue

        mime = str(info.get("mime") or "").lower()
        if mime not in SUPPORTED_VIDEO_MIMES:
            continue

        video_url = info.get("url")
        if not isinstance(video_url, str) or not video_url.startswith(("http://", "https://")):
            continue

        is_safe, license_name = is_attribution_free_license(info.get("extmetadata"))
        if not is_safe:
            continue

        raw_duration = info.get("duration")
        try:
            duration = float(raw_duration)
        except (TypeError, ValueError, OverflowError):
            continue
        if not math.isfinite(duration) or duration < minimum_duration or duration < 1:
            continue

        try:
            width = int(info.get("width") or 0)
            height = int(info.get("height") or 0)
        except (TypeError, ValueError, OverflowError):
            continue
        if aspect != VideoAspect.square and not _matches_aspect(width, height, aspect):
            continue

        item = MaterialInfo()
        item.provider = "wikimedia"
        item.url = video_url
        item.duration = int(duration)
        item.source_info = _build_source_info(
            page, info, search_term, license_name, width, height, mime
        )
        items.append(item)
    return items


def search_videos(
    search_term: str,
    minimum_duration: int,
    video_aspect: VideoAspect = VideoAspect.portrait,
    *,
    verify: bool = True,
) -> List[MaterialInfo]:
    """Search Public Domain and CC0 Wikimedia Commons videos matching aspect and duration."""
    aspect = VideoAspect(video_aspect)
    logger.info(f"searching videos on wikimedia commons: term={search_term!r}")
    pages = _query_commons(search_term, "video", limit=50, verify=verify)
    items = _filter_video_pages(pages, search_term, minimum_duration, aspect)
    if len(items) < 3 and len(pages) >= 5:
        cc0_pages = _query_commons(
            f'{search_term} incategory:"CC-Zero"', "video", limit=50, verify=verify
        )
        seen_urls = {item.url for item in items}
        for item in _filter_video_pages(cc0_pages, search_term, minimum_duration, aspect):
            if item.url not in seen_urls:
                seen_urls.add(item.url)
                items.append(item)
    return items


def _filter_image_pages(
    pages: list[dict[str, Any]],
    search_term: str,
    aspect: VideoAspect,
    min_width: int,
    min_height: int,
) -> tuple[List[MaterialInfo], List[MaterialInfo]]:
    preferred: List[MaterialInfo] = []
    secondary: List[MaterialInfo] = []
    for page in pages:
        imageinfo = page.get("imageinfo")
        if not isinstance(imageinfo, list) or not imageinfo or not isinstance(imageinfo[0], dict):
            continue
        info = imageinfo[0]
        if str(info.get("mediatype") or "").upper() != "BITMAP":
            continue

        mime = str(info.get("mime") or "").lower()
        if mime not in SUPPORTED_IMAGE_MIMES:
            continue

        is_safe, license_name = is_attribution_free_license(info.get("extmetadata"))
        if not is_safe:
            continue

        try:
            width = int(info.get("width") or 0)
            height = int(info.get("height") or 0)
        except (TypeError, ValueError, OverflowError):
            continue
        if width < min_width or height < min_height:
            continue

        image_url = info.get("thumburl") or info.get("url")
        if not isinstance(image_url, str) or not image_url.startswith(("http://", "https://")):
            continue

        item = MaterialInfo()
        item.provider = "wikimedia"
        item.url = image_url
        item.duration = 0
        item.source_info = _build_source_info(
            page, info, search_term, license_name, width, height, mime
        )
        if aspect == VideoAspect.square or _matches_aspect(width, height, aspect):
            preferred.append(item)
        else:
            secondary.append(item)
    return preferred, secondary


def search_images(
    search_term: str,
    video_aspect: VideoAspect = VideoAspect.portrait,
    *,
    min_width: int = 800,
    min_height: int = 600,
    thumb_width: int = 1920,
    verify: bool = True,
) -> List[MaterialInfo]:
    """Search Public Domain and CC0 Wikimedia Commons images for Ken Burns fallback."""
    aspect = VideoAspect(video_aspect)
    logger.info(f"searching images on wikimedia commons: term={search_term!r}")
    pages = _query_commons(
        search_term,
        "bitmap",
        limit=50,
        thumb_width=thumb_width,
        verify=verify,
    )
    preferred, secondary = _filter_image_pages(
        pages, search_term, aspect, min_width, min_height
    )
    if len(preferred) + len(secondary) < 3 and len(pages) >= 5:
        cc0_pages = _query_commons(
            f'{search_term} incategory:"CC-Zero"',
            "bitmap",
            limit=50,
            thumb_width=thumb_width,
            verify=verify,
        )
        seen_urls = {item.url for item in preferred + secondary}
        extra_pref, extra_sec = _filter_image_pages(
            cc0_pages, search_term, aspect, min_width, min_height
        )
        for item in extra_pref:
            if item.url not in seen_urls:
                seen_urls.add(item.url)
                preferred.append(item)
        for item in extra_sec:
            if item.url not in seen_urls:
                seen_urls.add(item.url)
                secondary.append(item)

    return preferred + secondary


def download_image(
    image_url: str,
    save_dir: str,
    *,
    verify: bool = True,
) -> str:
    """Download and verify a Wikimedia Commons image, returning its local path."""
    os.makedirs(save_dir, exist_ok=True)
    url_hash = utils.md5(image_url.split("#", 1)[0])
    ext = Path(urlsplit(image_url).path).suffix.lower()
    if ext not in {".jpg", ".jpeg", ".png", ".webp"}:
        ext = ".jpg"
    dest_path = os.path.join(save_dir, f"img-{url_hash}{ext}")
    if os.path.exists(dest_path) and os.path.getsize(dest_path) > 0:
        return dest_path

    temp_path = ""
    try:
        with tempfile.NamedTemporaryFile(
            mode="wb",
            prefix=f".img-{url_hash}-",
            suffix=ext,
            dir=save_dir,
            delete=False,
        ) as temp_file:
            temp_path = temp_file.name
            with trace_http_call(
                "GET",
                requests.get,
                image_url,
                headers=request_headers(),
                proxies=config.proxy,
                verify=verify,
                timeout=(30, 120),
                stream=True,
            ) as response:
                response.raise_for_status()
                downloaded = 0
                for chunk in response.iter_content(chunk_size=65536):
                    if chunk:
                        downloaded += len(chunk)
                        if downloaded > MAX_IMAGE_DOWNLOAD_BYTES:
                            raise ValueError("wikimedia image download exceeds limit")
                        temp_file.write(chunk)

        if os.path.getsize(temp_path) == 0:
            return ""
        with Image.open(temp_path) as img:
            img.verify()

        os.replace(temp_path, dest_path)
        temp_path = ""
        return dest_path
    except (UnidentifiedImageError, OSError, ValueError, requests.RequestException) as exc:
        logger.warning(
            "failed to download wikimedia image: "
            f"error={type(exc).__name__}, detail={_redact_proxy_credentials(exc)}"
        )
        return ""
    finally:
        if temp_path and os.path.exists(temp_path):
            try:
                os.remove(temp_path)
            except OSError:
                pass
