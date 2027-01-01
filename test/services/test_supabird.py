"""SupaBird publisher: upload, draft or schedule, and its place in cross-posting."""

import json
import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch

import requests

from app.config import config
from app.models import const
from app.models.schema import VideoParams
from app.services import state as sm
from app.services import supabird
from app.services import task as tm

API = "https://api.supabird.io"
UPLOAD_URL = "https://api.supabird.io/mcp/uploads/single-use-token"
STORAGE_URL = "https://storage.example.com/clip?signature=secret-signature"
KEY = "sb_live_test_only_key"
SETTINGS = {
    "supabird_enabled": True,
    "supabird_api_key": KEY,
    "supabird_social_set": "Studio",
    "supabird_networks": ["x", "linkedin"],
    "supabird_auto_upload": True,
    "supabird_publish_mode": "draft",
}


def _response(status, payload=None, headers=None):
    response = requests.Response()
    response.status_code = status
    response._content = b"" if payload is None else json.dumps(payload).encode()
    response.headers.update(headers or {})
    return response


class _FakeSupaBird:
    """Answers like the API and its upload links; tests override single routes."""

    def __init__(self, **routes):
        self.calls = []
        self.routes = {
            ("POST", f"{API}/v1/media"): [
                _response(201, {"id": "m1", "upload_url": UPLOAD_URL})
            ],
            ("POST", f"{UPLOAD_URL}/video-url"): [
                _response(200, {
                    "uploadUrl": STORAGE_URL,
                    "headers": {"Content-Type": "video/mp4"},
                    "r2_key": "videos/clip",
                })
            ],
            ("PUT", STORAGE_URL): [_response(200)],
            ("POST", UPLOAD_URL): [_response(200, {"success": True})],
            ("GET", f"{API}/v1/media/m1"): [_response(200, {"status": "ready"})],
            ("POST", f"{API}/v1/drafts"): [_response(201, {"id": "d1"})],
            ("POST", f"{API}/v1/posts"): [
                _response(201, {"id": "p1", "scheduled_at": "2027-01-05T09:00:00Z"})
            ],
        }
        for route, answers in routes.items():
            method, url = route.split(" ", 1)
            self.routes[(method, url)] = answers

    def _answer(self, method, url, **kwargs):
        self.calls.append((method, url, kwargs))
        answers = self.routes[(method, url)]
        answer = answers.pop(0) if len(answers) > 1 else answers[0]
        if isinstance(answer, Exception):
            raise answer
        return answer

    def patches(self):
        return [
            patch.object(
                supabird.requests, name,
                side_effect=lambda url, name=name, **kw: self._answer(
                    name.upper(), url, **kw
                ),
            )
            for name in ("get", "post", "put")
        ]

    def urls(self):
        return [url for _, url, _ in self.calls]

    def body(self, url):
        return next(kw["json"] for _, called, kw in self.calls if called == url)


class _SupaBirdTestCase(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.video = str(Path(directory.name, "final-1.mp4"))
        Path(self.video).write_bytes(b"local video fixture")
        sleep = patch.object(supabird.time, "sleep")
        self.sleep = sleep.start()
        self.addCleanup(sleep.stop)
        duration = patch.object(supabird, "_video_duration", return_value=5.0)
        duration.start()
        self.addCleanup(duration.stop)

    def fake(self, **routes):
        fake = _FakeSupaBird(**routes)
        for active in fake.patches():
            active.start()
            self.addCleanup(active.stop)
        return fake

    def send(self, **overrides):
        service = supabird.SupaBirdService({**SETTINGS, **overrides})
        return service.send_video(self.video, "Three coffee facts")


class TestSendVideo(_SupaBirdTestCase):
    def test_saves_a_draft_by_default_and_never_schedules(self):
        fake = self.fake()
        settings = {k: v for k, v in SETTINGS.items() if k != "supabird_publish_mode"}

        result = supabird.SupaBirdService(settings).send_video(self.video, "Coffee")

        self.assertEqual(
            result,
            {"provider": "supabird", "success": True, "status": "draft", "post_id": "d1"},
        )
        self.assertNotIn(f"{API}/v1/posts", fake.urls())
        self.assertEqual(
            fake.body(f"{API}/v1/drafts"),
            {
                "text": "Coffee",
                "networks": ["x", "linkedin"],
                "media_ids": ["m1"],
                "social_set": "Studio",
            },
        )

    def test_api_key_goes_only_to_the_api(self):
        fake = self.fake()

        self.assertTrue(self.send()["success"])

        for _, url, kwargs in fake.calls:
            authorization = (kwargs.get("headers") or {}).get("Authorization")
            is_api = url.startswith(f"{API}/v1/")
            self.assertEqual(authorization, f"Bearer {KEY}" if is_api else None, url)
            self.assertIs(kwargs["allow_redirects"], False)

    def test_next_slot_schedules_without_posting_now(self):
        fake = self.fake()

        result = self.send(supabird_publish_mode="next_slot")

        self.assertEqual(result["status"], "scheduled")
        self.assertEqual(result["scheduled_at"], "2027-01-05T09:00:00Z")
        body = fake.body(f"{API}/v1/posts")
        self.assertIs(body["next_slot"], True)
        self.assertNotIn("post_now", body)
        self.assertNotIn("tiktok", body)

    def test_tiktok_needs_the_users_privacy_and_consent_only_to_schedule(self):
        fake = self.fake()
        tiktok = {"supabird_networks": ["tiktok"], "supabird_publish_mode": "next_slot"}

        missing_privacy = self.send(**tiktok)
        missing_consent = self.send(**tiktok, supabird_tiktok_privacy="SELF_ONLY")
        self.assertFalse(missing_privacy["success"])
        self.assertFalse(missing_consent["success"])
        self.assertEqual(fake.calls, [])

        self.assertTrue(self.send(supabird_networks=["tiktok"])["success"])
        result = self.send(
            **tiktok,
            supabird_tiktok_privacy="SELF_ONLY",
            supabird_tiktok_music_consent=True,
        )
        self.assertTrue(result["success"])
        self.assertEqual(
            fake.body(f"{API}/v1/posts")["tiktok"],
            {"privacy": "SELF_ONLY", "music_consent": True, "ai_generated": True},
        )

    def test_invalid_settings_send_nothing(self):
        fake = self.fake()
        for overrides in (
            {"supabird_enabled": False},
            {"supabird_api_key": ""},
            {"supabird_networks": []},
            {"supabird_networks": ["myspace"]},
            {"supabird_publish_mode": "now"},
        ):
            with self.subTest(overrides=overrides):
                self.assertFalse(self.send(**overrides)["success"])
        self.assertEqual(fake.calls, [])

    def test_a_202_answer_is_followed_until_the_job_completes(self):
        fake = self.fake(**{
            f"POST {API}/v1/posts": [_response(202, {"job_id": "j1"})],
            f"GET {API}/v1/jobs/j1": [
                _response(200, {"status": "running"}),
                _response(200, {
                    "status": "completed", "http_status": 201, "result": {"id": "p9"},
                }),
            ],
        })

        result = self.send(supabird_publish_mode="next_slot")

        self.assertEqual((result["success"], result["post_id"]), (True, "p9"))
        self.assertEqual(fake.urls().count(f"{API}/v1/posts"), 1)

    def test_a_failed_job_is_reported(self):
        self.fake(**{
            f"POST {API}/v1/posts": [_response(202, {"job_id": "j1"})],
            f"GET {API}/v1/jobs/j1": [_response(200, {
                "status": "completed",
                "http_status": 409,
                "result": {"error": "no_free_slot", "message": "No free slot."},
            })],
        })

        result = self.send(supabird_publish_mode="next_slot")

        self.assertFalse(result["success"])
        self.assertIn("No free slot.", result["error"])

    def test_api_errors_give_a_clear_message(self):
        cases = (
            (401, {"error": "invalid_api_key"}, "rejected the API key"),
            (402, {"error": "plan_required"}, "Pro or trial plan"),
            (
                409,
                {"error": "social_set_required", "social_sets": [{"name": "Studio"}]},
                "several social sets",
            ),
        )
        for status, payload, expected in cases:
            with self.subTest(status=status):
                fake = self.fake(**{f"POST {API}/v1/media": [_response(status, payload)]})
                result = self.send()
                self.assertFalse(result["success"])
                self.assertIn(expected, result["error"])
                self.assertNotIn(KEY, result["error"])
                self.assertEqual(len(fake.calls), 1)

    def test_rate_limit_waits_for_retry_after(self):
        fake = self.fake(**{f"POST {API}/v1/drafts": [
            _response(429, {"error": "rate_limited"}, {"Retry-After": "7"}),
            _response(201, {"id": "d2"}),
        ]})

        self.assertEqual(self.send()["post_id"], "d2")

        self.sleep.assert_any_call(7)
        self.assertEqual(fake.urls().count(f"{API}/v1/drafts"), 2)

    def test_rate_limit_gives_up(self):
        fake = self.fake(**{f"POST {API}/v1/media": [
            _response(429, {"error": "rate_limited"}, {"Retry-After": "600"})
        ]})

        result = self.send()

        self.assertIn("Retry after 600 seconds", result["error"])
        self.assertEqual(len(fake.calls), 1)

    def test_failed_upload_creates_no_post_and_hides_the_upload_link(self):
        for answer in (
            _response(500),
            requests.ConnectionError(f"cannot reach {STORAGE_URL}"),
        ):
            with self.subTest(answer=answer):
                fake = self.fake(**{f"PUT {STORAGE_URL}": [answer]})
                result = self.send()
                self.assertFalse(result["success"])
                self.assertIn("Uploading the video failed", result["error"])
                self.assertNotIn("signature", result["error"])
                self.assertNotIn(f"{API}/v1/drafts", fake.urls())

    def test_a_lost_answer_is_not_retried(self):
        fake = self.fake(**{f"POST {API}/v1/drafts": [requests.ReadTimeout("slow")]})

        result = self.send()

        self.assertIn("check SupaBird before sending", result["error"])
        self.assertEqual(fake.urls().count(f"{API}/v1/drafts"), 1)

    def test_an_answer_without_a_post_id_is_not_a_success(self):
        self.fake(**{f"POST {API}/v1/drafts": [_response(201, {})]})

        self.assertFalse(self.send()["success"])

    def test_a_skipped_network_is_not_a_success(self):
        self.fake(**{f"POST {API}/v1/posts": [_response(201, {
            "id": "p1",
            "cross_post": {"skipped": [{"network": "linkedin", "reason": "too long"}]},
        })]})

        result = self.send(supabird_publish_mode="next_slot")

        self.assertFalse(result["success"])
        self.assertIn("linkedin: too long", result["error"])
        self.assertEqual(result["post_id"], "p1")

    def test_missing_video_sends_nothing(self):
        fake = self.fake()

        result = supabird.SupaBirdService(SETTINGS).send_video(
            self.video + ".missing", "Coffee"
        )

        self.assertFalse(result["success"])
        self.assertEqual(fake.calls, [])


class TestSupaBirdCrossPost(_SupaBirdTestCase):
    def _run(self, settings, change_after_queueing=None, **routes):
        fake = self.fake(**routes)
        released = threading.Event()
        state = sm.MemoryState()
        task_id = "supabird-task"
        state.update_task(
            task_id,
            state=const.TASK_STATE_COMPLETE,
            cross_post_state=const.CROSS_POST_STATE_PENDING,
        )
        with ThreadPoolExecutor(max_workers=1) as executor:
            blocker = executor.submit(released.wait, 10)
            try:
                with (
                    patch.dict(config.app, settings),
                    patch.object(sm, "state", state),
                    patch.object(tm, "_cross_post_executor", executor),
                    patch.object(
                        tm.llm, "generate_social_metadata",
                        return_value={"caption": "Coffee facts"},
                    ),
                    patch.object(tm.upload_post, "cross_post_video") as upload_post,
                ):
                    error = tm._schedule_cross_post(
                        task_id, [self.video], VideoParams(video_subject="Coffee"),
                        "Prepared script", [], "public",
                        supabird_settings=supabird.supabird_service.snapshot(),
                    )
                    self.assertIsNone(error)
                    with tm._cross_post_registry_lock:
                        future = tm._cross_post_futures[task_id]
                    config.app.update(change_after_queueing or {})
                    released.set()
                    future.result(timeout=10)
                    upload_post.assert_not_called()
            finally:
                released.set()
                blocker.result(timeout=10)
        return fake, state.get_task(task_id)

    def test_queued_job_keeps_the_settings_it_was_queued_with(self):
        fake, task = self._run(SETTINGS, change_after_queueing={
            "supabird_api_key": "another-account",
            "supabird_social_set": "Other",
            "supabird_networks": ["bluesky"],
            "supabird_publish_mode": "next_slot",
        })

        self.assertEqual(task["cross_post_state"], const.CROSS_POST_STATE_COMPLETE)
        self.assertNotIn(f"{API}/v1/posts", fake.urls())
        body = fake.body(f"{API}/v1/drafts")
        self.assertEqual(body["social_set"], "Studio")
        self.assertEqual(body["networks"], ["x", "linkedin"])
        self.assertEqual(body["text"], "Coffee facts")
        self.assertEqual(fake.calls[0][2]["headers"]["Authorization"], f"Bearer {KEY}")

    def test_a_failure_leaves_the_finished_video_alone(self):
        _, task = self._run(SETTINGS, **{
            f"POST {API}/v1/media": [_response(402, {"error": "plan_required"})]
        })

        self.assertEqual(task["state"], const.TASK_STATE_COMPLETE)
        self.assertEqual(task["cross_post_state"], const.CROSS_POST_STATE_FAILED)
        self.assertIn("Pro or trial plan", task["cross_post_error"])
        self.assertNotIn(KEY, json.dumps(task, default=str))


if __name__ == "__main__":
    unittest.main()
