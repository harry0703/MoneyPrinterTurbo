from hashlib import sha256
from unittest.mock import Mock

import requests

from app.services import vicevox
from app.services.state import MemoryState


def reply(payload, status=200):
    return Mock(status_code=status, json=Mock(return_value=payload))


def live_state(monkeypatch, task_id="task"):
    state = MemoryState()
    state.update_task(task_id)
    monkeypatch.setattr(vicevox.sm, "state", state)
    return state


def test_upload_and_reconcile_batch_without_reposting(tmp_path, monkeypatch):
    live_state(monkeypatch)
    video = tmp_path / "final.mp4"
    video.write_bytes(b"finished video")
    required = {"content-type": "video/mp4", "x-amz-checksum-sha256": "checksum"}
    completed = {"account_id": "b", "id": "two", "status": "succeeded"}
    request = Mock(
        side_effect=[
            reply(
                {
                    "asset": {"id": "asset"},
                    "outcome": "upload_required",
                    "upload_url": "https://storage.invalid/upload",
                    "required_headers": required,
                }
            ),
            reply({"status": "processing"}),
            reply({"status": "ready"}),
            reply(
                {
                    "actions": [
                        completed,
                        {"account_id": "a", "id": "one", "status": "running"},
                    ]
                }
            ),
            requests.Timeout(),
            reply({"id": "one", "status": "failed"}),
        ]
    )
    monkeypatch.setattr(vicevox.requests, "request", request)

    def put(url, *, data, headers, **kwargs):
        assert url == "https://storage.invalid/upload"
        assert headers == required
        assert data.read() == video.read_bytes()
        return reply({})

    monkeypatch.setattr(vicevox.requests, "put", put)
    monkeypatch.setattr(vicevox.time, "sleep", lambda _: None)
    args = video, "task", 1, "caption", "/workspaces/ws", ["a", "b"], "secret"
    first = vicevox._publish(*args)
    assert [r["status"] for r in first] == ["running", "succeeded"]
    second = vicevox._publish(*args)
    assert [r["status"] for r in second] == ["failed", "succeeded"]
    intent, finalize, ready, post, poll, retry = request.call_args_list
    assert (
        intent.kwargs["json"]["checksum_sha256"]
        == sha256(video.read_bytes()).hexdigest()
    )
    assert finalize.args[1].endswith("/media/asset/finalize")
    assert ready.args[0] == "GET"
    assert post.kwargs["json"] == {
        "type": "post",
        "account_ids": ["a", "b"],
        "text": "caption",
        "media": ["asset"],
    }
    receipt = (tmp_path / ".vicevox-1.json").read_text()
    assert post.kwargs["headers"]["Idempotency-Key"] not in receipt
    assert "secret" not in receipt
    assert retry == poll
    assert retry.args == ("GET", vicevox.API + "/actions/one")


def test_lost_post_response_is_never_resubmitted(tmp_path, monkeypatch):
    state = live_state(monkeypatch)
    video = tmp_path / "final.mp4"
    video.touch()
    request = Mock(
        side_effect=[
            reply(
                {
                    "outcome": "already_present",
                    "asset": {"id": "asset", "status": "ready"},
                }
            ),
            requests.Timeout("sensitive request detail"),
        ]
    )
    monkeypatch.setattr(vicevox.requests, "request", request)
    for _ in range(2):
        vicevox._run("task", [video], "", "/workspaces/ws", ["account"], "secret")
        assert state.get_task("task")["vicevox_results"][0]["accounts"] == [
            {"account_id": "account", "status": "unknown"}
        ]
    assert request.call_count == 2


def test_disabled_and_full_queue(monkeypatch):
    state = live_state(monkeypatch)
    settings = dict(
        vicevox_enabled=True,
        vicevox_auto_upload=False,
        vicevox_api_key="secret",
        vicevox_workspace_id="ws",
        vicevox_account_ids=["account"],
    )
    monkeypatch.setattr(vicevox.config, "app", settings)
    slots = Mock()
    monkeypatch.setattr(vicevox, "_slots", slots)
    vicevox.schedule("task", ["final.mp4"], "")
    slots.acquire.assert_not_called()
    settings["vicevox_auto_upload"] = True
    slots.acquire.return_value = False
    vicevox.schedule("task", ["final.mp4"], "")
    assert state.get_task("task")["vicevox_error"] == "ViceVox publish queue is full"


def test_failed_media_check_never_creates_an_action(tmp_path, monkeypatch):
    state = live_state(monkeypatch)
    video = tmp_path / "final.mp4"
    video.touch()
    request = Mock(
        return_value=reply(
            {"outcome": "already_present", "asset": {"id": "asset", "status": "failed"}}
        )
    )
    monkeypatch.setattr(vicevox.requests, "request", request)
    vicevox._run("task", [video], "", "/workspaces/ws", ["account"], "secret")
    assert (
        state.get_task("task")["vicevox_results"][0]["accounts"][0]["status"]
        == "failed"
    )
    assert request.call_count == 1
    assert not (tmp_path / ".vicevox-1.json").exists()


def test_deleted_queued_task_is_not_uploaded_or_posted(tmp_path, monkeypatch):
    state = live_state(monkeypatch)
    video = tmp_path / "final.mp4"
    video.touch()
    settings = dict(
        vicevox_enabled=True,
        vicevox_auto_upload=True,
        vicevox_api_key="secret",
        vicevox_workspace_id="ws",
        vicevox_account_ids=["account"],
    )
    monkeypatch.setattr(vicevox.config, "app", settings)
    slots = Mock()
    slots.acquire.return_value = True
    monkeypatch.setattr(vicevox, "_slots", slots)
    jobs = []

    class Queue:
        def submit(self, fn, *args):
            future = Mock()
            jobs.append(lambda: fn(*args))
            future.add_done_callback.side_effect = lambda callback: jobs.append(
                lambda: callback(future)
            )
            return future

    monkeypatch.setattr(vicevox, "_executor", Queue())
    request = Mock()
    monkeypatch.setattr(vicevox.requests, "request", request)
    vicevox.schedule("task", [video], "caption")
    state.delete_task("task")
    jobs[0]()
    jobs[1]()
    request.assert_not_called()
    assert not (tmp_path / ".vicevox-1.json").exists()
    slots.release.assert_called_once_with()


def test_deleted_task_between_upload_and_post_leaves_no_receipt(tmp_path, monkeypatch):
    state = live_state(monkeypatch)
    video = tmp_path / "final.mp4"
    video.touch()

    def request(method, url, **kwargs):
        if method == "POST" and url.endswith("/actions"):
            raise AssertionError("deleted task must not be posted")
        state.delete_task("task")
        return reply(
            {
                "outcome": "already_present",
                "asset": {"id": "asset", "status": "ready"},
            }
        )

    monkeypatch.setattr(vicevox.requests, "request", request)
    vicevox._run("task", [video], "", "/workspaces/ws", ["account"], "secret")
    assert state.get_task("task") is None
    assert not (tmp_path / ".vicevox-1.json").exists()


def test_deleted_task_after_first_video_skips_the_rest(tmp_path, monkeypatch):
    state = live_state(monkeypatch)
    first = tmp_path / "one.mp4"
    second = tmp_path / "two.mp4"
    first.touch()
    second.touch()
    uploads = []

    def request(method, url, **kwargs):
        if method == "POST" and url.endswith("/media"):
            uploads.append(kwargs["json"]["filename"])
            return reply(
                {
                    "outcome": "already_present",
                    "asset": {"id": "asset", "status": "ready"},
                }
            )
        if method == "POST" and url.endswith("/actions"):
            return reply(
                {
                    "actions": [
                        {"account_id": "account", "id": "one", "status": "succeeded"}
                    ]
                }
            )
        raise AssertionError(f"unexpected ViceVox call {method} {url}")

    monkeypatch.setattr(vicevox.requests, "request", request)
    original_patch = state.patch_task

    def patch_then_delete(task_id, **kwargs):
        saved = original_patch(task_id, **kwargs)
        if saved and "vicevox_results" in kwargs:
            state.delete_task(task_id)
        return saved

    monkeypatch.setattr(state, "patch_task", patch_then_delete)
    vicevox._run(
        "task", [first, second], "", "/workspaces/ws", ["account"], "secret"
    )
    assert uploads == ["one.mp4"]
    assert (tmp_path / ".vicevox-1.json").exists()
    assert not (tmp_path / ".vicevox-2.json").exists()
    assert state.get_task("task") is None
