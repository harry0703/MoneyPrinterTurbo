"""Offline tests for publishing through Rizamo."""

import json
from pathlib import Path
from unittest.mock import patch

import pytest
import requests

from app.config import config
from app.models import const
from app.models.schema import VideoParams
from app.services import rizamo, upload_post
from app.services import state as sm
from app.services import task as tm


KEY = "riz_test_not_a_real_key"
UPLOAD_URL = "https://files.example.test/part"
SETTINGS = {
    "rizamo_enabled": True,
    "rizamo_api_key": KEY,
    "rizamo_accounts": ["tiktok/cafe", "instagram/cafe"],
}


def _account(network, handle="cafe", profile="prof_1", **changes):
    return {
        "id": f"acc_{network}_{handle}_{profile}",
        "network": network,
        "handle": f"@{handle}",
        "name": handle,
        "profileId": profile,
        "status": "connected",
        "billing": "active",
        "capabilities": ["publish"],
        **changes,
    }


def _response(status, payload=None, headers=None):
    response = requests.Response()
    response.status_code = status
    response._content = b"" if payload is None else json.dumps(payload).encode()
    response.headers.update(headers or {})
    return response


class FakeRizamo:
    """Keeps one state per post, like the real API, and records every call."""

    def __init__(self, accounts=None):
        self.accounts = accounts or [_account("tiktok"), _account("instagram")]
        self.calls = []
        self.uploaded = b""
        self.posts = {}
        self.by_key = {}
        self.publishes = 0
        self.part_size = None
        self.target_updates = {}
        self.hooks = {}

    def paths(self, method):
        return [path for verb, path, _ in self.calls if verb == method]

    def request(self, method, url, **kwargs):
        path = url.removeprefix(rizamo.RizamoService.API_BASE)
        self.calls.append((method, path, kwargs))
        assert kwargs["allow_redirects"] is False
        if url.startswith(UPLOAD_URL):
            assert "Authorization" not in (kwargs.get("headers") or {})
            if method == "PUT":
                body = kwargs["data"]
                chunk = b"".join(iter(lambda: body.read(4), b""))
                assert len(chunk) == len(body)
                self.uploaded += chunk
            return _response(200)
        assert kwargs["headers"]["Authorization"] == f"Bearer {KEY}"
        hook = self.hooks.get((method, path.rsplit("/", 1)[-1]))
        if hook:
            answer = hook()
            if answer is not None:
                return answer
        if path == "/accounts":
            return _response(200, {"items": self.accounts})
        if path == "/media":
            size = kwargs["json"]["size"]
            step = self.part_size or size
            sizes = [min(step, size - start) for start in range(0, size, step)]
            return _response(201, {
                "media": {"id": "med_1", "status": "uploading"},
                "upload": {
                    "parts": [
                        {"url": f"{UPLOAD_URL}/{n}?sig=secret", "headers": {"Content-Type": "video/mp4"}, "size": s}
                        for n, s in enumerate(sizes)
                    ],
                    "complete": {"url": f"{UPLOAD_URL}/complete"} if len(sizes) > 1 else None,
                },
            })
        if path == "/media/med_1":
            return _response(200, {"id": "med_1", "status": "ready"})
        if path == "/posts":
            return self._create(kwargs)
        post = self.posts[path.split("/")[2]]
        if path.endswith("/publish"):
            self._publish(post)
        return _response(200, post)

    def _create(self, kwargs):
        key = kwargs["headers"]["Idempotency-Key"]
        if key not in self.by_key:
            post = {
                "id": f"post_{len(self.posts) + 1}",
                "status": "draft",
                "targets": [
                    {"accountId": t["accountId"], "network": t["accountId"].split("_")[1], "status": "pending"}
                    for t in kwargs["json"]["targets"]
                ],
            }
            self.by_key[key] = self.posts[post["id"]] = post
        return _response(201, self.by_key[key])

    def _publish(self, post):
        self.publishes += 1
        post["status"] = "published"
        for target in post["targets"]:
            target.update(status="published", url=f"https://{target['network']}.test/1")
            target.update(self.target_updates.get(target["network"], {}))


@pytest.fixture
def fake():
    server = FakeRizamo()
    with (
        patch.object(rizamo.requests, "request", side_effect=server.request),
        patch.object(rizamo.time, "sleep"),
    ):
        yield server


@pytest.fixture
def video(tmp_path):
    path = tmp_path / "final-1.mp4"
    path.write_bytes(b"0123456789")
    return str(path)


def _publish(video, text="Hello", settings=SETTINGS, is_wanted=lambda: True, on_draft=lambda _: True):
    service = rizamo.RizamoService(settings)
    return service.publish_video(
        video, text, service.resolve_accounts(),
        idempotency_key="mpt-task-1", is_wanted=is_wanted, on_draft=on_draft,
    )


def _body(fake):
    return next(kwargs["json"] for method, path, kwargs in fake.calls if (method, path) == ("POST", "/posts"))


def test_publishes_a_draft_once_its_id_is_saved(fake, video):
    saved = []

    def on_draft(post_id):
        saved.append(post_id)
        assert fake.publishes == 0
        return True

    outcome = _publish(video, on_draft=on_draft)

    assert outcome["success"] is True
    assert outcome["post_id"] == "post_1"
    assert saved == ["post_1"]
    assert fake.uploaded == b"0123456789"
    assert _body(fake)["status"] == "draft"
    assert [r["platform"] for r in outcome["results"]] == ["tiktok", "instagram"]


def test_tiktok_gets_a_draft_and_other_networks_the_text(fake, video):
    _publish(video)
    tiktok, instagram = _body(fake)["targets"]
    assert tiktok == {"accountId": "acc_tiktok_cafe_prof_1", "options": {"tiktok": {"draft": True}}}
    assert instagram["text"] == "Hello"
    assert instagram["options"] == {"instagram": {"isAiGenerated": True}}


def test_a_tiktok_draft_is_not_called_published(fake, video):
    outcome = _publish(video)
    assert outcome["success"] is True
    assert [r["status"] for r in outcome["results"]] == ["sent_as_draft", "published"]
    assert "TikTok app" in outcome["results"][0]["detail"]


def test_a_large_file_goes_up_in_parts_and_is_completed(fake, video):
    fake.part_size = 4
    assert _publish(video)["success"] is True
    assert fake.uploaded == b"0123456789"
    assert any(path.endswith("/complete") for path in fake.paths("POST"))


def test_nothing_is_sent_when_the_post_id_cannot_be_saved(fake, video):
    outcome = _publish(video, on_draft=lambda _: False)
    assert outcome["success"] is False
    assert outcome["post_id"] == "post_1"
    assert fake.publishes == 0


@pytest.mark.parametrize("answers, uploads", [([False], 0), ([True, False], 1)])
def test_a_deleted_task_is_never_published(fake, video, answers, uploads):
    remaining = iter(answers)
    outcome = _publish(video, is_wanted=lambda: next(remaining))
    assert outcome["success"] is False
    assert "deleted" in outcome["error"]
    assert len(fake.paths("PUT")) == uploads
    assert not fake.posts


def test_a_lost_create_answer_reuses_the_same_draft(fake, video):
    lost = []

    def lose_once():
        if not lost:
            lost.append(True)
            fake._create(fake.calls[-1][2])
            raise requests.exceptions.ReadTimeout("lost")

    fake.hooks[("POST", "posts")] = lose_once
    assert _publish(video)["success"] is True
    assert len(fake.posts) == 1


def test_a_lost_publish_answer_is_read_back_and_not_repeated(fake, video):
    def lose():
        fake._publish(fake.posts["post_1"])
        raise requests.exceptions.ReadTimeout("lost")

    fake.hooks[("POST", "publish")] = lose
    assert _publish(video)["success"] is True
    assert fake.publishes == 1


def test_a_publish_that_never_arrived_is_sent_again(fake, video):
    failures = iter([True])

    def fail_once():
        if next(failures, False):
            raise requests.exceptions.ConnectionError("down")

    fake.hooks[("POST", "publish")] = fail_once
    assert _publish(video)["success"] is True
    assert fake.publishes == 1
    assert len(fake.posts) == 1


@pytest.mark.parametrize("update, expected", [
    ({"status": "failed", "error": "The video is too long"}, "instagram: The video is too long"),
    ({"status": "unknown"}, "check the account before publishing again"),
    ({"status": "pending", "waiting": "Instagram's daily limit"}, "not published yet, Instagram's daily limit"),
])
def test_one_network_that_is_not_live_is_not_a_success(fake, video, update, expected):
    fake.target_updates["instagram"] = {"url": None, **update}
    outcome = _publish(video)
    assert outcome["success"] is False
    assert expected in outcome["error"]
    assert "post_1" in outcome["error"]
    assert outcome["results"][0]["status"] == "sent_as_draft"


def test_waiting_for_the_networks_has_a_limit(fake, video):
    fake.target_updates["instagram"] = {"status": "publishing"}
    clock = iter(range(0, 10**7, 1000))
    with patch.object(rizamo.time, "monotonic", side_effect=lambda: next(clock)):
        outcome = _publish(video)
    assert outcome["success"] is False
    assert "still in progress" in outcome["error"]


def test_errors_and_logs_never_hold_the_key_or_signed_links(fake, video):
    messages = []
    sink = rizamo.logger.add(messages.append, level="DEBUG")

    def refuse(method, url, **kwargs):
        if url.startswith(UPLOAD_URL):
            raise requests.exceptions.ConnectionError(f"failed for {url} with {KEY}")
        return fake.request(method, url, **kwargs)

    try:
        with patch.object(rizamo.requests, "request", side_effect=refuse):
            outcome = _publish(video)
    finally:
        rizamo.logger.remove(sink)
    text = json.dumps(outcome) + "".join(messages)
    assert outcome["success"] is False
    assert KEY not in text
    assert "sig=secret" not in text


@pytest.mark.parametrize("status, payload, expected", [
    (401, {"error": {"message": "no"}}, "rejected the API key"),
    (403, {"error": {"message": "The key needs accounts:read"}}, "The key needs accounts:read"),
    (502, None, "status 502"),
])
def test_account_errors_are_readable(fake, status, payload, expected):
    fake.hooks[("GET", "accounts")] = lambda: _response(status, payload)
    with pytest.raises(rizamo.RizamoError, match=expected):
        rizamo.RizamoService(SETTINGS).resolve_accounts()


@pytest.mark.parametrize("accounts, chosen, expected", [
    ([_account("tiktok")], ["instagram/cafe"], "not connected"),
    ([_account("instagram", billing="unpaid")], ["instagram/cafe"], "not connected"),
    ([_account("instagram", status="disconnected")], ["instagram/cafe"], "not connected"),
    ([_account("youtube")], ["youtube/cafe"], "not connected"),
    ([_account("instagram"), _account("instagram", profile="prof_2")], ["instagram/cafe"], "more than one"),
    ([_account("instagram"), _account("tiktok", profile="prof_2")], ["instagram/cafe", "tiktok/cafe"], "different Rizamo profiles"),
    ([_account("instagram")], [], "no Rizamo account"),
])
def test_accounts_are_checked_before_any_upload(fake, accounts, chosen, expected):
    fake.accounts = accounts
    with pytest.raises(rizamo.RizamoError, match=expected):
        rizamo.RizamoService({**SETTINGS, "rizamo_accounts": chosen}).resolve_accounts()
    assert not fake.paths("POST")


def test_text_fits_each_network():
    text = "word " * 800
    assert len(rizamo.fit_text("bluesky", text)) <= 300
    assert len(rizamo.fit_text("linkedin", text)) <= 3000
    emoji = rizamo.fit_text("threads", "Great day 🎉❤️ " * 60)
    assert 400 < rizamo._threads_length(emoji) <= 500
    assert rizamo.fit_text("threads", "é" * 500) == "é" * 500


def _run(state, video_paths, platforms=(), settings=SETTINGS):
    with patch.object(sm, "state", state), patch.object(tm.llm, "generate_social_metadata", return_value={"caption": "Caption"}) as metadata:
        tm._run_cross_post("job", tuple(video_paths), "Coffee", "Script", "en", tuple(platforms), "public", rizamo_settings=settings)
    return metadata


@pytest.fixture
def state():
    memory = sm.MemoryState()
    memory.update_task("job", state=const.TASK_STATE_COMPLETE, cross_post_state=const.CROSS_POST_STATE_PENDING)
    return memory


def test_job_publishes_with_rizamo_alone(fake, video, state):
    with patch.object(upload_post, "cross_post_video") as other:
        metadata = _run(state, [video, video])
    other.assert_not_called()
    assert metadata.call_args.kwargs["platform"] == "tiktok"
    task = state.get_task("job")
    assert task["cross_post_state"] == const.CROSS_POST_STATE_COMPLETE
    assert [r["video_index"] for r in task["cross_post_results"]] == [1, 2]
    assert _body(fake)["text"] == "Caption"


def test_job_keeps_both_publishers_apart(fake, video, state):
    with patch.object(upload_post, "cross_post_video", return_value={"success": False, "error": "Upload-Post is down"}):
        _run(state, [video], platforms=["tiktok"])
    task = state.get_task("job")
    assert task["cross_post_state"] == const.CROSS_POST_STATE_FAILED
    assert task["cross_post_error"] == "Upload-Post is down"
    assert task["cross_post_results"][1]["success"] is True


def test_job_stops_when_the_task_is_deleted_after_the_first_video(fake, video, state):
    original = fake._publish

    def publish_then_delete(post):
        original(post)
        state.delete_task("job")

    fake._publish = publish_then_delete
    _run(state, [video, video, video])
    assert fake.publishes == 1
    assert len(fake.posts) == 1
    assert state.get_task("job") is None


def test_queued_job_keeps_the_key_and_accounts_it_was_queued_with(fake, video, state):
    captured = {}
    with (
        patch.dict(config.app, {**SETTINGS, "rizamo_auto_upload": True, "upload_post_enabled": False}),
        patch.object(sm, "state", state),
        patch.object(tm._cross_post_executor, "submit", side_effect=lambda fn, *args: captured.update(args=args) or tm.Future()),
    ):
        assert tm._schedule_cross_post(
            "job", [video], VideoParams(video_subject="Coffee"), "Script", [], "public",
            rizamo_settings=rizamo.rizamo_service.snapshot(),
        ) is None
        config.app.update(rizamo_api_key="riz_other_key", rizamo_accounts=["instagram/other"])
        with patch.object(tm.llm, "generate_social_metadata", return_value={}):
            tm._run_cross_post(*captured["args"])
    tm._unregister_cross_post_future("job")
    tm._cross_post_slots.release()
    assert state.get_task("job")["cross_post_state"] == const.CROSS_POST_STATE_COMPLETE
    assert KEY not in json.dumps(state.get_task("job"))


def test_example_config_is_off_by_default():
    text = Path(config.root_dir, "config.example.toml").read_text(encoding="utf-8")
    assert "rizamo_enabled = false" in text
    assert "rizamo_auto_upload = false" in text
