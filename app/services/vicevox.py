"""Publish completed MP4s to a ViceVox workspace."""

import hashlib
import json
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.parse import quote
from uuid import NAMESPACE_URL, uuid5

import requests
from loguru import logger

from app.config import config
from app.services import state as sm

API = "https://api.vicevox.com/v1"
_executor = ThreadPoolExecutor(max_workers=2, thread_name_prefix="mpt-vicevox")
_limit = config.app.get("vicevox_max_pending_tasks", 10)
_slots = threading.BoundedSemaphore(max(1, _limit) if type(_limit) is int else 10)


class _Rejected(ValueError):
    """ViceVox rejected the request before creating actions."""


class _Gone(Exception):
    """The task record was deleted; stop the rest of the publish batch."""


def _require_task(task_id):
    if sm.state.get_task(task_id) is None:
        raise _Gone


def _api(method, path, key, *, headers=None, **kwargs):
    response = requests.request(
        method,
        API + path,
        headers={"Authorization": f"Bearer {key}", **(headers or {})},
        timeout=75,
        allow_redirects=False,
        **kwargs,
    )
    if response.status_code in {400, 401, 403, 404, 422, 429}:
        raise _Rejected(f"ViceVox rejected the request (HTTP {response.status_code})")
    if not 200 <= response.status_code < 300:
        raise ValueError(f"ViceVox returned HTTP {response.status_code}")
    return response.json()


def _upload(path, workspace, key):
    with path.open("rb") as video:
        checksum = hashlib.file_digest(video, "sha256").hexdigest()
        video.seek(0)
        intent = _api(
            "POST",
            workspace + "/media",
            key,
            json={
                "filename": path.name,
                "mime_type": "video/mp4",
                "bytes": path.stat().st_size,
                "checksum_sha256": checksum,
            },
        )
        asset = intent["asset"]
        route = workspace + "/media/" + quote(asset["id"], safe="")
        if intent["outcome"] == "upload_required":
            response = requests.put(
                intent["upload_url"],
                data=video,
                headers=intent["required_headers"],
                timeout=300,
                allow_redirects=False,
            )
            if not 200 <= response.status_code < 300:
                raise ValueError("ViceVox storage upload failed")
            asset = _api("POST", route + "/finalize", key)
        elif intent["outcome"] != "already_present":
            raise ValueError("Unrecognized ViceVox upload outcome")

    deadline = time.monotonic() + 180
    while (
        asset["status"] in {"uploading", "processing"} and time.monotonic() < deadline
    ):
        time.sleep(2)
        asset = _api("GET", route, key)
    if asset["status"] != "ready":
        raise ValueError("ViceVox media did not become ready")
    return intent["asset"]["id"]


def _post(task_id, index, subject, workspace, accounts, key, media):
    try:
        batch = _api(
            "POST",
            workspace + "/actions",
            key,
            headers={
                "Idempotency-Key": str(
                    uuid5(NAMESPACE_URL, f"vicevox:{task_id}:{index}")
                )
            },
            json={
                "type": "post",
                "account_ids": accounts,
                "text": subject,
                "media": [media],
            },
        )
    except _Rejected:
        results = [
            {"account_id": account, "action_id": None, "status": "failed"}
            for account in accounts
        ]
    else:
        actions = {a["account_id"]: a for a in batch["actions"]}
        results = [
            _account_result(account, actions.get(account, {})) for account in accounts
        ]
    return results


def _publish(path, task_id, index, subject, workspace, accounts, key):
    # Claim this output before the write. A timeout or process exit can leave
    # an empty receipt: without action IDs the only safe result is unknown.
    receipt = path.parent / f".vicevox-{index}.json"
    if not receipt.exists():
        _require_task(task_id)
        media = _upload(path, workspace, key)
        # Check again before claiming the receipt so a deletion cannot leave a
        # file that looks like a post was attempted.
        _require_task(task_id)
        try:
            claim = receipt.open("x", encoding="utf-8")
        except FileExistsError:
            pass
        else:
            with claim:
                results = _post(
                    task_id, index, subject, workspace, accounts, key, media
                )
                json.dump({"workspace": workspace, "results": results}, claim)
    try:
        saved = json.loads(receipt.read_text(encoding="utf-8"))
    except ValueError:
        return [{"account_id": account, "status": "unknown"} for account in accounts]
    if saved["workspace"] != workspace:
        raise ValueError("ViceVox workspace changed")

    results = saved["results"]
    for result in results:
        handle = result["action_id"]
        if not handle or result["status"] in {"succeeded", "failed", "cancelled"}:
            continue
        try:
            for _ in range(4):
                action = _api(
                    "GET",
                    "/actions/" + quote(handle, safe=""),
                    key,
                    params={"wait": 60},
                )
                result.update(_account_result(result["account_id"], action))
                if action["status"] not in {"queued", "running"}:
                    break
        except (requests.RequestException, ValueError, KeyError):
            pass  # Keep the last known status and handle for reconciliation.
    return results


def _account_result(account, action):
    status = action.get("status")
    if status not in {
        "succeeded",
        "failed",
        "queued",
        "running",
        "needs_input",
        "needs_approval",
        "cancelled",
    }:
        status = "unknown"
    if (action.get("error") or {}).get("code") == "outcome_unknown":
        status = "unknown"
    return {"account_id": account, "action_id": action.get("id"), "status": status}


def _run(task_id, paths, subject, workspace, accounts, key):
    results = []
    for index, video in enumerate(paths, 1):
        try:
            _require_task(task_id)
        except _Gone:
            return
        path = Path(video)
        try:
            outcomes = _publish(path, task_id, index, subject, workspace, accounts, key)
        except _Gone:
            return
        except Exception:
            # Provider exceptions may contain a signed upload URL or headers.
            status = (
                "unknown"
                if (path.parent / f".vicevox-{index}.json").exists()
                else "failed"
            )
            outcomes = [
                {"account_id": account, "status": status} for account in accounts
            ]
        results.append({"video_index": index, "accounts": outcomes})
        # A missing task cannot keep this result, so later videos must not post.
        if not sm.state.patch_task(task_id, vicevox_results=results):
            return


def schedule(task_id, paths, subject):
    settings = dict(config.app)
    if (
        settings.get("vicevox_enabled") is not True
        or settings.get("vicevox_auto_upload") is not True
    ):
        return
    key = settings.get("vicevox_api_key")
    workspace = settings.get("vicevox_workspace_id")
    accounts = settings.get("vicevox_account_ids")
    if not (
        isinstance(key, str)
        and key.strip()
        and isinstance(workspace, str)
        and workspace.strip()
        and isinstance(accounts, list)
        and accounts
        and all(isinstance(a, str) and a.strip() for a in accounts)
    ):
        sm.state.patch_task(task_id, vicevox_error="Incomplete ViceVox configuration")
        return
    if not _slots.acquire(blocking=False):
        sm.state.patch_task(task_id, vicevox_error="ViceVox publish queue is full")
        return
    try:
        future = _executor.submit(
            _run,
            task_id,
            tuple(paths),
            subject,
            "/workspaces/" + quote(workspace.strip(), safe=""),
            list(dict.fromkeys(account.strip() for account in accounts)),
            key.strip(),
        )
    except RuntimeError:
        _slots.release()
        sm.state.patch_task(
            task_id, vicevox_error="ViceVox publish queue is unavailable"
        )
        return

    def finished(job):
        _slots.release()
        if not job.cancelled() and job.exception():
            logger.warning("ViceVox worker failed for task {}", task_id)

    future.add_done_callback(finished)
