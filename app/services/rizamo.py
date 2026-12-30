"""
Rizamo integration: publish finished videos to the user's own social accounts.

Docs: https://docs.rizamo.com

The video is uploaded first and the post is created as a draft. Its ID is saved
in the task before the draft is sent, so a failure up to that point has published
nothing, and afterwards the post itself says what happened. Sending is only ever
repeated for that same draft, never with a second post.
"""

import os
import time
import unicodedata
from typing import Callable

import requests
from loguru import logger

from app.config import config
from app.utils import utils
from app.utils.request_logging import trace_http_call


# Networks offered here, with the longest text each one takes. X is left out
# because it charges for every post, which an unattended job must not do.
TEXT_LIMITS = {
    "tiktok": 2200,
    "instagram": 2200,
    "facebook": 5000,
    "threads": 500,
    "linkedin": 3000,
    "bluesky": 300,
}
_AI_LABEL_NETWORKS = frozenset({"instagram", "facebook", "threads"})
_ATTEMPTS = 3
_RETRY_DELAY_SECONDS = 2
_MAX_RETRY_DELAY_SECONDS = 60
_MEDIA_READY_TIMEOUT_SECONDS = 300
_POST_STATUS_TIMEOUT_SECONDS = 3600
_POLL_INTERVAL_SECONDS = 5


class RizamoError(Exception):
    """A readable failure. `uncertain` means the request may have arrived."""

    def __init__(self, message: str, *, status: int = 0, uncertain: bool = False):
        super().__init__(message)
        self.status = status
        self.uncertain = uncertain


class _FilePart:
    """Part of an open file as a request body, read in small blocks, never whole."""

    def __init__(self, file, offset: int, size: int):
        file.seek(offset)
        self._file = file
        self._size = size
        self._left = size

    def __len__(self) -> int:
        return self._size

    def read(self, size: int = -1) -> bytes:
        size = self._left if size is None or size < 0 else min(size, self._left)
        data = self._file.read(size) if size else b""
        self._left -= len(data)
        return data


def split_account(entry: str) -> tuple[str, str]:
    """Split a saved account, such as "instagram/cafelumen"."""
    network, _, handle = str(entry).partition("/")
    return network.strip().lower(), handle.strip().lstrip("@")


def _account_entry(account: dict) -> str:
    handle = str(account.get("handle") or account.get("name") or "").lstrip("@")
    return f"{account.get('network')}/{handle}"


def _can_publish(account: dict) -> bool:
    return (
        account.get("network") in TEXT_LIMITS
        and "publish" in (account.get("capabilities") or [])
        and account.get("status") != "disconnected"
        and account.get("billing") == "active"
    )


def _threads_length(text: str) -> int:
    # Threads counts an emoji as its UTF-8 bytes and any other character as one.
    return sum(
        len(char.encode("utf-8"))
        if ord(char) > 0xFFFF
        or char in "\u200d\ufe0f\u20e3"
        or unicodedata.category(char) == "So"
        else 1
        for char in text
    )


def fit_text(network: str, text: str) -> str:
    limit = TEXT_LIMITS[network]
    text = utils.cut_at_word(text, limit)
    if network == "threads":
        while (excess := _threads_length(text) - limit) > 0:
            text = utils.cut_at_word(text, max(0, len(text) - max(1, excess // 4)))
    return text


class RizamoService:
    API_BASE = "https://api.rizamo.com/v1"

    def __init__(self, settings: dict | None = None):
        # A queued publish keeps the key and accounts chosen when it was queued.
        # Only the in-memory job carries this snapshot; it is never task metadata.
        self._settings = dict(settings) if settings is not None else None

    def _setting(self, key: str, default):
        settings = config.app if self._settings is None else self._settings
        return settings.get(key, default)

    def snapshot(self) -> dict:
        return {
            "rizamo_enabled": self.enabled,
            "rizamo_api_key": self.api_key,
            "rizamo_accounts": self.accounts,
        }

    @property
    def enabled(self) -> bool:
        return self._setting("rizamo_enabled", False) is True

    @property
    def api_key(self) -> str:
        return str(self._setting("rizamo_api_key", "") or "").strip()

    @property
    def accounts(self) -> list[str]:
        return list(self._setting("rizamo_accounts", []) or [])

    @property
    def auto_upload(self) -> bool:
        return self._setting("rizamo_auto_upload", False) is True

    @property
    def networks(self) -> list[str]:
        return list(dict.fromkeys(split_account(entry)[0] for entry in self.accounts))

    def is_configured(self) -> bool:
        return bool(self.enabled and self.api_key)

    def _call(
        self,
        method: str,
        path: str,
        *,
        body: dict | None = None,
        idempotency_key: str = "",
        attempts: int = _ATTEMPTS,
    ) -> dict:
        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "User-Agent": "MoneyPrinterTurbo",
        }
        if idempotency_key:
            headers["Idempotency-Key"] = idempotency_key
        for attempt in range(1, attempts + 1):
            delay = _RETRY_DELAY_SECONDS * attempt
            try:
                response = trace_http_call(
                    "REQUEST",
                    requests.request,
                    method,
                    f"{self.API_BASE}{path}",
                    headers=headers,
                    json=body,
                    timeout=60,
                    allow_redirects=False,
                )
            except requests.exceptions.RequestException as exc:
                # The exception text can hold the address and headers: name its type only.
                error = RizamoError(
                    f"could not reach Rizamo ({type(exc).__name__})", uncertain=True
                )
            else:
                if 200 <= response.status_code < 300:
                    try:
                        result = response.json()
                    except ValueError:
                        result = None
                    if isinstance(result, dict):
                        return result
                    raise RizamoError("Rizamo returned an invalid response", uncertain=True)
                error = self._http_error(response)
                if response.status_code == 429:
                    retry_after = response.headers.get("Retry-After", "")
                    if retry_after.isdigit():
                        delay = min(int(retry_after), _MAX_RETRY_DELAY_SECONDS)
                elif response.status_code < 500:
                    raise error
            if attempt == attempts:
                raise error
            time.sleep(delay)
        raise RizamoError("Rizamo was not called")

    @staticmethod
    def _http_error(response) -> RizamoError:
        status = response.status_code
        if status == 401:
            return RizamoError("Rizamo rejected the API key", status=status)
        message = ""
        try:
            message = response.json()["error"]["message"]
        except (ValueError, KeyError, TypeError):
            pass
        return RizamoError(
            str(message or f"Rizamo answered with status {status}"),
            status=status,
            uncertain=status >= 500,
        )

    def list_accounts(self) -> list[dict]:
        """The connected accounts that can publish here, one call and no retries."""
        items = self._call("GET", "/accounts", attempts=1).get("items")
        return [
            {**account, "entry": _account_entry(account)}
            for account in (items if isinstance(items, list) else [])
            if isinstance(account, dict) and _can_publish(account)
        ]

    def resolve_accounts(self) -> list[dict]:
        """Match the chosen accounts to connected ones before anything is uploaded."""
        if not self.accounts:
            raise RizamoError("no Rizamo account is selected")
        items = self._call("GET", "/accounts").get("items")
        usable = [a for a in (items or []) if isinstance(a, dict) and _can_publish(a)]
        chosen = []
        for entry in dict.fromkeys(self.accounts):
            wanted = split_account(entry)
            matches = [
                account
                for account in usable
                if (wanted[0], wanted[1].casefold())
                == (account["network"], split_account(_account_entry(account))[1].casefold())
            ]
            if not matches:
                raise RizamoError(f"{entry} is not connected or cannot publish in Rizamo")
            if len(matches) > 1:
                raise RizamoError(f"{entry} is connected to more than one Rizamo profile")
            chosen.append(matches[0])
        if len({account.get("profileId") for account in chosen}) > 1:
            raise RizamoError("the selected accounts belong to different Rizamo profiles")
        return chosen

    def _upload_media(self, video_path: str, profile_id: str) -> str:
        size = os.path.getsize(video_path)
        answer = self._call(
            "POST",
            "/media",
            body={"contentType": "video/mp4", "size": size, "profileId": profile_id},
        )
        media_id = answer["media"]["id"]
        upload = answer.get("upload") or {}
        offset = 0
        with open(video_path, "rb") as video_file:
            for part in upload.get("parts") or []:
                self._put_part(video_file, offset, part)
                offset += part["size"]
        if offset != size:
            raise RizamoError("the video file changed while it was being uploaded")
        if upload.get("complete"):
            self._send_file_request("POST", upload["complete"]["url"])

        deadline = time.monotonic() + _MEDIA_READY_TIMEOUT_SECONDS
        while True:
            status = self._call("GET", f"/media/{media_id}").get("status")
            if status == "ready":
                return media_id
            if status == "failed":
                raise RizamoError("Rizamo could not read the video file")
            if time.monotonic() >= deadline:
                raise RizamoError("Rizamo did not finish receiving the video in time")
            time.sleep(_POLL_INTERVAL_SECONDS)

    def _put_part(self, video_file, offset: int, part: dict) -> None:
        self._send_file_request(
            "PUT",
            part["url"],
            headers=part.get("headers") or {},
            body=lambda: _FilePart(video_file, offset, part["size"]),
        )

    @staticmethod
    def _send_file_request(method: str, url: str, headers=None, body=None) -> None:
        # Upload links are signed, so they stay out of logs and errors. Repeating
        # one is safe: it always writes the same bytes to the same place.
        for attempt in range(1, _ATTEMPTS + 1):
            try:
                response = requests.request(
                    method,
                    url,
                    headers=headers,
                    data=body() if body else None,
                    timeout=300,
                    allow_redirects=False,
                )
                status = response.status_code
                if 200 <= status < 300:
                    return
                error = RizamoError(f"the video upload answered with status {status}")
                if status < 500 and status != 429:
                    raise error
            except requests.exceptions.RequestException as exc:
                error = RizamoError(f"the video upload failed ({type(exc).__name__})")
            if attempt == _ATTEMPTS:
                raise error
            time.sleep(_RETRY_DELAY_SECONDS * attempt)

    @staticmethod
    def _targets(accounts: list[dict], text: str) -> list[dict]:
        targets = []
        for account in accounts:
            network = account["network"]
            target = {"accountId": account["id"]}
            if network == "tiktok":
                # TikTok asks the creator for its choices on every post, so an
                # unattended job sends a draft to finish in the TikTok app.
                target["options"] = {"tiktok": {"draft": True}}
            else:
                target["text"] = fit_text(network, text)
                if network in _AI_LABEL_NETWORKS:
                    target["options"] = {network: {"isAiGenerated": True}}
            targets.append(target)
        return targets

    def _send_draft(self, post_id: str) -> None:
        for attempt in range(1, _ATTEMPTS + 1):
            try:
                self._call("POST", f"/posts/{post_id}/publish", attempts=1)
                return
            except RizamoError as exc:
                if not exc.uncertain and exc.status != 429:
                    raise
                # The answer was lost: the post says whether it was sent.
                if self._call("GET", f"/posts/{post_id}").get("status") != "draft":
                    return
                if attempt == _ATTEMPTS:
                    raise
                time.sleep(_RETRY_DELAY_SECONDS * attempt)

    def _wait_for_post(self, post_id: str) -> dict:
        """Follow the post until every account has an answer from its network."""
        deadline = time.monotonic() + _POST_STATUS_TIMEOUT_SECONDS
        while True:
            targets = self._call("GET", f"/posts/{post_id}").get("targets") or []
            open_targets = [
                t for t in targets if t.get("status") in {"pending", "publishing"}
            ]
            waiting = [t for t in open_targets if t.get("waiting")]
            # A network's daily limit can hold a post for hours. Rizamo sends it
            # later by itself, so do not keep a worker busy until then.
            if (
                not open_targets
                or len(waiting) == len(open_targets)
                or time.monotonic() >= deadline
            ):
                return self._outcome(post_id, targets)
            time.sleep(_POLL_INTERVAL_SECONDS)

    @staticmethod
    def _outcome(post_id: str, targets: list[dict]) -> dict:
        results, problems = [], []
        for target in targets:
            network = str(target.get("network") or "unknown")
            status = target.get("status")
            result = {"platform": network, "status": status}
            if target.get("url"):
                result["url"] = target["url"]
            detail = target.get("error") or target.get("waiting")
            if detail:
                result["detail"] = str(detail)
            results.append(result)
            if status == "published":
                if network == "tiktok":
                    # Delivered, but nobody can see it until the creator posts it.
                    result["status"] = "sent_as_draft"
                    result["detail"] = "finish and post it in the TikTok app"
                continue
            if status == "failed":
                problems.append(f"{network}: {detail or 'the network refused the post'}")
            elif status == "unknown":
                problems.append(
                    f"{network}: not confirmed, check the account before publishing again"
                )
            else:
                problems.append(f"{network}: not published yet, {detail or 'still in progress'}")
        if not targets:
            problems.append("Rizamo returned no accounts for this post")
        outcome = {
            "success": not problems,
            "service": "rizamo",
            "post_id": post_id,
            "results": results,
        }
        if problems:
            outcome["error"] = f"Rizamo post {post_id}: " + "; ".join(problems)
        return outcome

    def publish_video(
        self,
        video_path: str,
        text: str,
        accounts: list[dict],
        *,
        idempotency_key: str,
        is_wanted: Callable[[], bool],
        on_draft: Callable[[str], bool],
    ) -> dict:
        """
        Publish one video to accounts from `resolve_accounts`.

        `is_wanted` says whether the task still exists. `on_draft` saves the post
        ID and must return True: without a saved ID the draft is not sent.
        """
        post_id = ""
        try:
            if not is_wanted():
                raise RizamoError("the task was deleted; nothing was published")
            profile_id = accounts[0]["profileId"]
            media_id = self._upload_media(video_path, profile_id)
            if not is_wanted():
                raise RizamoError("the task was deleted; nothing was published")
            post = self._call(
                "POST",
                "/posts",
                body={
                    "profileId": profile_id,
                    "text": text,
                    "mediaIds": [media_id],
                    "targets": self._targets(accounts, text),
                    "status": "draft",
                },
                idempotency_key=f"{idempotency_key}-{media_id}",
            )
            post_id = post["id"]
            if not on_draft(post_id):
                raise RizamoError(
                    f"the post ID could not be saved; draft {post_id} was not published"
                )
            self._send_draft(post_id)
            outcome = self._wait_for_post(post_id)
        except (RizamoError, OSError, KeyError, TypeError) as exc:
            error = (
                str(exc)
                if isinstance(exc, (RizamoError, OSError))
                else "Rizamo returned an invalid response"
            )
            if post_id and post_id not in error:
                error = f"{error}; check Rizamo post {post_id} before publishing again"
            outcome = {"success": False, "service": "rizamo", "error": error}
            if post_id:
                outcome["post_id"] = post_id

        if outcome["success"]:
            logger.info(f"video sent through Rizamo, post_id: {post_id}")
        else:
            logger.warning(f"Rizamo publish failed: {outcome['error']}")
        return outcome


# Singleton instance
rizamo_service = RizamoService()
