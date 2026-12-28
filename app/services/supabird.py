"""
SupaBird API integration: save finished videos as drafts, or put them in the
next free posting slot, on X, LinkedIn, Threads, Bluesky, Instagram and TikTok.

Docs: https://api.supabird.io/v1/docs
"""
import os
import time
from urllib.parse import quote, urlsplit

import requests
from loguru import logger

from app.config import config
from app.utils import utils
from app.utils.request_logging import trace_http_call

NETWORKS = ("x", "linkedin", "threads", "bluesky", "instagram", "tiktok")
DEFAULT_NETWORKS = ["x"]
# "draft" saves the post in SupaBird's Drafts. "next_slot" also schedules it.
PUBLISH_MODES = ("draft", "next_slot")
TIKTOK_PRIVACY_LEVELS = (
    "PUBLIC_TO_EVERYONE",
    "MUTUAL_FOLLOW_FRIENDS",
    "FOLLOWER_OF_CREATOR",
    "SELF_ONLY",
)

_MAX_VIDEO_BYTES = 512 * 1024 * 1024
_MAX_TEXT_LENGTH = 25000
_MAX_RATE_LIMIT_RETRIES = 2
_MAX_RETRY_AFTER_SECONDS = 65
_POLL_INTERVAL_SECONDS = 3
_POLL_TIMEOUT_SECONDS = 600

_SETTING_KEYS = (
    "supabird_enabled",
    "supabird_api_key",
    "supabird_social_set",
    "supabird_networks",
    "supabird_publish_mode",
    "supabird_tiktok_privacy",
    "supabird_tiktok_music_consent",
)


class SupaBirdError(Exception):
    """A failed step, with a message that is safe to show and log."""

    def __init__(self, message: str, outcome_unknown: bool = False):
        super().__init__(message)
        # True when the request may have reached SupaBird although no answer came.
        self.outcome_unknown = outcome_unknown


def _error_from_response(response) -> SupaBirdError:
    try:
        body = response.json()
    except ValueError:
        body = None
    body = body if isinstance(body, dict) else {}
    code = body.get("error")
    message = body.get("message") or f"HTTP {response.status_code}"
    status = response.status_code

    if status == 401:
        return SupaBirdError(
            "SupaBird rejected the API key. Create a new one in SupaBird under "
            "Profile, API & Apps."
        )
    if status == 402:
        if code == "credits_exhausted":
            return SupaBirdError(f"SupaBird credits are used up: {message}")
        return SupaBirdError(
            "SupaBird needs a Pro or trial plan for API access. "
            "It is a paid app with a free trial."
        )
    if status == 429:
        retry_after = response.headers.get("Retry-After", "")
        wait = f" Retry after {retry_after} seconds." if retry_after.isdigit() else ""
        return SupaBirdError(f"SupaBird rate limit reached.{wait}")
    if code == "social_set_required":
        names = ", ".join(
            str(item.get("name") if isinstance(item, dict) else item)
            for item in body.get("social_sets") or []
        )
        return SupaBirdError(
            "This SupaBird account has several social sets. Enter one in the "
            f"Social set setting{': ' + names if names else '.'}"
        )
    return SupaBirdError(
        f"SupaBird request failed ({status}): {message}",
        outcome_unknown=status >= 500,
    )


class SupaBirdService:
    API_BASE = "https://api.supabird.io"

    def __init__(self, settings: dict | None = None):
        # A queued job keeps the account, destinations and mode chosen when it
        # was queued, whatever the WebUI changes afterwards.
        self._settings = dict(settings) if settings is not None else None

    def _setting(self, key: str, default):
        settings = config.app if self._settings is None else self._settings
        return settings.get(key, default)

    def snapshot(self) -> dict:
        source = config.app if self._settings is None else self._settings
        snapshot = {key: source[key] for key in _SETTING_KEYS if key in source}
        if isinstance(snapshot.get("supabird_networks"), list):
            snapshot["supabird_networks"] = list(snapshot["supabird_networks"])
        return snapshot

    @property
    def api_key(self) -> str:
        return str(self._setting("supabird_api_key", "") or "").strip()

    @property
    def enabled(self) -> bool:
        return self._setting("supabird_enabled", False) is True

    @property
    def auto_upload(self) -> bool:
        return self._setting("supabird_auto_upload", False) is True

    @property
    def social_set(self) -> str:
        return str(self._setting("supabird_social_set", "") or "").strip()

    @property
    def networks(self) -> list:
        value = self._setting("supabird_networks", DEFAULT_NETWORKS)
        return list(value) if isinstance(value, (list, tuple)) else []

    @property
    def publish_mode(self) -> str:
        return self._setting("supabird_publish_mode", "draft")

    def is_configured(self) -> bool:
        return bool(self.api_key and self.enabled)

    def settings_problem(self) -> str:
        """Why the saved settings can't be sent, or "" when they can."""
        if not self.is_configured():
            return "SupaBird is not configured"
        if not self.networks or any(n not in NETWORKS for n in self.networks):
            return "Choose SupaBird networks from: " + ", ".join(NETWORKS)
        if self.publish_mode not in PUBLISH_MODES:
            return 'supabird_publish_mode must be "draft" or "next_slot"'
        if self.publish_mode == "next_slot" and "tiktok" in self.networks:
            if self._setting("supabird_tiktok_privacy", "") not in TIKTOK_PRIVACY_LEVELS:
                return "Choose who can see TikTok posts before scheduling them"
            if self._setting("supabird_tiktok_music_consent", False) is not True:
                return (
                    "Agree to TikTok's Music Usage Confirmation before "
                    "scheduling TikTok posts"
                )
        return ""

    def _send(self, method: str, path: str, payload: dict | None = None):
        """One API call. Only a 429 is retried: SupaBird did nothing with it."""
        send = getattr(requests, method.lower())
        for attempt in range(_MAX_RATE_LIMIT_RETRIES + 1):
            kwargs = {
                "headers": {"Authorization": f"Bearer {self.api_key}"},
                "timeout": 60,
                "allow_redirects": False,
            }
            if payload is not None:
                kwargs["json"] = payload
            try:
                response = trace_http_call(
                    method, send, f"{self.API_BASE}{path}", **kwargs
                )
            except requests.exceptions.RequestException as exc:
                raise SupaBirdError(
                    f"Could not reach SupaBird ({type(exc).__name__})",
                    outcome_unknown=True,
                ) from None

            if response.status_code == 429 and attempt < _MAX_RATE_LIMIT_RETRIES:
                retry_after = response.headers.get("Retry-After", "")
                wait = int(retry_after) if retry_after.isdigit() else 5
                if wait <= _MAX_RETRY_AFTER_SECONDS:
                    logger.warning(f"SupaBird rate limit, retrying in {wait} seconds")
                    time.sleep(wait)
                    continue
            if not 200 <= response.status_code < 300:
                raise _error_from_response(response)
            try:
                body = response.json()
            except ValueError:
                body = None
            if not isinstance(body, dict):
                raise SupaBirdError(
                    "SupaBird returned an invalid response", outcome_unknown=True
                )
            return response.status_code, body

    def _call(self, method: str, path: str, payload: dict | None = None) -> dict:
        status, body = self._send(method, path, payload)
        if status != 202:
            return body
        job_id = body.get("job_id")
        if not isinstance(job_id, str) or not job_id:
            raise SupaBirdError(
                "SupaBird accepted the request without a job id", outcome_unknown=True
            )
        return self._wait_for_job(job_id)

    def _wait_for_job(self, job_id: str) -> dict:
        deadline = time.monotonic() + _POLL_TIMEOUT_SECONDS
        while time.monotonic() < deadline:
            time.sleep(_POLL_INTERVAL_SECONDS)
            try:
                _, job = self._send("GET", f"/v1/jobs/{quote(job_id, safe='')}")
            except SupaBirdError as exc:
                raise SupaBirdError(
                    f"{exc} (job {job_id})", outcome_unknown=True
                ) from None
            if job.get("status") == "running":
                continue
            result = job.get("result")
            result = result if isinstance(result, dict) else {}
            http_status = job.get("http_status")
            if job.get("status") == "completed" and not (
                isinstance(http_status, int) and http_status >= 300
            ):
                return result
            message = result.get("message") or job.get("error") or "unknown error"
            raise SupaBirdError(f"SupaBird job {job_id} failed: {message}")
        raise SupaBirdError(
            f"SupaBird job {job_id} is still running", outcome_unknown=True
        )

    def _check_link(self, url) -> str:
        if not isinstance(url, str) or urlsplit(url).scheme != "https":
            raise SupaBirdError("SupaBird gave no usable upload link")
        return url

    def _transfer(self, send, url: str, step: str, **kwargs):
        """
        Upload steps go to single-use links, so they never carry the API key.
        The links are secrets too: they are neither traced nor put in errors.
        """
        try:
            response = send(url, allow_redirects=False, **kwargs)
        except requests.exceptions.RequestException as exc:
            raise SupaBirdError(f"{step} failed ({type(exc).__name__})") from None
        if not 200 <= response.status_code < 300:
            raise SupaBirdError(f"{step} failed (HTTP {response.status_code})")
        return response

    def upload_media(self, video_path: str) -> str:
        """Upload one video and return its media id once SupaBird has it ready."""
        if not os.path.isfile(video_path):
            raise SupaBirdError(f"Video file not found: {video_path}")
        size = os.path.getsize(video_path)
        if size > _MAX_VIDEO_BYTES:
            raise SupaBirdError("SupaBird accepts videos up to 512 MB")
        filename = os.path.basename(video_path)[-200:]
        content_type = (
            "video/quicktime" if filename.lower().endswith(".mov") else "video/mp4"
        )

        upload = self._call(
            "POST",
            "/v1/media",
            {"type": "video", "filename": filename, "content_type": content_type},
        )
        media_id = upload.get("id")
        if not isinstance(media_id, str) or not media_id:
            raise SupaBirdError("SupaBird returned an upload without an id")
        upload_url = self._check_link(upload.get("upload_url"))

        target = self._transfer(
            requests.post,
            f"{upload_url}/video-url",
            "Preparing the video upload",
            json={
                "filename": filename,
                "mimeType": content_type,
                "size": size,
                "duration": _video_duration(video_path),
            },
            headers={"Accept": "application/json"},
            timeout=60,
        )
        try:
            target = target.json()
            storage_url = self._check_link(target.get("uploadUrl"))
            r2_key = target["r2_key"]
        except (ValueError, KeyError, AttributeError, TypeError):
            raise SupaBirdError("SupaBird returned an invalid upload target") from None

        with open(video_path, "rb") as video_file:
            self._transfer(
                requests.put,
                storage_url,
                "Uploading the video",
                data=video_file,
                headers=target.get("headers") or {"Content-Type": content_type},
                timeout=(30, 900),
            )

        self._transfer(
            requests.post,
            upload_url,
            "Finishing the video upload",
            files={"video_r2_key": (None, r2_key)},
            headers={"Accept": "application/json"},
            timeout=120,
        )

        deadline = time.monotonic() + _POLL_TIMEOUT_SECONDS
        while time.monotonic() < deadline:
            state = self._call("GET", f"/v1/media/{quote(media_id, safe='')}")
            if state.get("status") == "ready":
                return media_id
            time.sleep(_POLL_INTERVAL_SECONDS)
        raise SupaBirdError("SupaBird did not finish processing the video in time")

    def send_video(self, video_path: str, text: str) -> dict:
        """Upload a video, then save it as a draft or schedule it. Never posts now."""
        status = "scheduled" if self.publish_mode == "next_slot" else "draft"
        problem = self.settings_problem()
        if problem:
            logger.warning(f"skip SupaBird: {problem}")
            return {"provider": "supabird", "success": False, "error": problem}

        post_sent = False
        try:
            logger.info("Uploading video to SupaBird...")
            media_id = self.upload_media(video_path)
            body = {
                "text": utils.cut_at_word(text, _MAX_TEXT_LENGTH),
                "networks": self.networks,
                "media_ids": [media_id],
            }
            if self.social_set:
                body["social_set"] = self.social_set
            path = "/v1/drafts"
            if status == "scheduled":
                path = "/v1/posts"
                body["next_slot"] = True
                if "tiktok" in self.networks:
                    body["tiktok"] = {
                        "privacy": self._setting("supabird_tiktok_privacy", ""),
                        "music_consent": True,
                        # The script and narration come from AI models.
                        "ai_generated": True,
                    }
            post_sent = True
            post = self._call("POST", path, body)
        except (SupaBirdError, OSError) as exc:
            error = str(exc)
            if post_sent and getattr(exc, "outcome_unknown", False):
                error += "; check SupaBird before sending this video again"
            logger.error(f"SupaBird: {error}")
            return {"provider": "supabird", "success": False, "error": error}

        post_id = post.get("id")
        if not isinstance(post_id, str) or not post_id:
            error = (
                "SupaBird returned no post id; "
                "check SupaBird before sending this video again"
            )
            logger.error(f"SupaBird: {error}")
            return {"provider": "supabird", "success": False, "error": error}

        result = {
            "provider": "supabird",
            "success": True,
            "status": status,
            "post_id": post_id,
        }
        if post.get("scheduled_at"):
            result["scheduled_at"] = post["scheduled_at"]

        cross_post = post.get("cross_post")
        cross_post = cross_post if isinstance(cross_post, dict) else {}
        warnings = _network_notes(post.get("warnings")) + _network_notes(
            cross_post.get("warnings")
        )
        if warnings:
            result["warnings"] = warnings
            logger.warning("SupaBird: " + "; ".join(warnings))
        skipped = _network_notes(cross_post.get("skipped"))
        if skipped:
            # The post exists, but not on every network that was asked for.
            result["success"] = False
            result["error"] = (
                "SupaBird scheduled the post but skipped: " + "; ".join(skipped)
            )
            logger.warning(result["error"])
            return result

        if status == "scheduled":
            logger.info(f"SupaBird scheduled the video, post id: {post_id}")
        else:
            logger.info(f"SupaBird saved the video as a draft, post id: {post_id}")
        return result


def _network_notes(entries) -> list:
    """Turn SupaBird's per-network warnings and skips into readable lines."""
    notes = []
    for entry in entries if isinstance(entries, list) else []:
        if isinstance(entry, dict):
            reason = entry.get("reason") or entry.get("message") or "no reason given"
            entry = f"{entry.get('network', 'unknown')}: {reason}"
        notes.append(str(entry))
    return notes


def _video_duration(video_path: str) -> float:
    """Seconds, or 0 when it can't be read: SupaBird accepts that."""
    try:
        from moviepy import VideoFileClip

        with VideoFileClip(video_path) as clip:
            return float(clip.duration or 0)
    except Exception as exc:
        logger.warning(f"could not read the video duration: {type(exc).__name__}")
        return 0


# Singleton instance
supabird_service = SupaBirdService()
