import io
from itertools import repeat
from types import SimpleNamespace
from unittest.mock import patch

import pytest
import requests
from PIL import Image

import cli
from app.config import config
from app.models.schema import MaterialInfo, VideoAspect, VideoParams
from app.providers.material import image
from app.services import clipcloud, material, state as sm, video
from app.services import task as task_service


KEY = "clip-synthetic-test-key"
CREATION_ID = "3f1d2c4b-5a6e-4b7c-8d9e-0a1b2c3d4e5f"
IMAGE_URL = "https://clipcloud.clipai.pro/images/abc.webp"


def _webp_bytes(width=64, height=96):
    buffer = io.BytesIO()
    Image.new("RGB", (width, height), (40, 120, 200)).save(buffer, format="WEBP")
    return buffer.getvalue()


def _response(payload, status_code=200, headers=None):
    return SimpleNamespace(
        status_code=status_code,
        headers=headers or {},
        json=lambda: payload,
    )


def _download(content, status_code=200):
    return SimpleNamespace(
        status_code=status_code,
        headers={"Content-Length": str(len(content))},
        iter_content=lambda chunk_size: iter((content,)),
        close=lambda: None,
    )


ACCEPTED = _response({"success": True, "creation_id": CREATION_ID})
IN_PROGRESS = _response(
    {"success": True, "message": "In progress", "status": "in_progress", "creation_id": CREATION_ID}
)
# Recorded from the live API for one FullHD-HQ-v image.
FINISHED = _response(
    {
        "success": True,
        "message": "Images processed succesfully",
        "creation_id": CREATION_ID,
        "cost": 3.4,
        "censored": 0,
        "results": [IMAGE_URL],
    }
)


# Recorded from the live API for a blocked image; the charge is refunded.
LIVE_BLOCK = {
    "success": False,
    "message": "Error! All images was censored.",
    "censored": 1,
    "creation_id": CREATION_ID,
}
BLOCKED = {**LIVE_BLOCK, "cost": 0, "free_cost": 0}


@pytest.fixture(autouse=True)
def restore_config(monkeypatch):
    monkeypatch.delenv("CLIPCLOUD_API_KEY", raising=False)
    original_app = dict(config.app)
    original_proxy = dict(config.proxy)
    for key in list(config.app):
        if key.startswith("clipcloud_"):
            del config.app[key]
    config.app.update({"clipcloud_api_key": KEY, "clipcloud_poll_interval": 1})
    config.proxy.clear()
    yield
    config.app.clear()
    config.app.update(original_app)
    config.proxy.clear()
    config.proxy.update(original_proxy)


@pytest.fixture
def no_sleep():
    with patch.object(clipcloud.time, "sleep") as sleep:
        yield sleep


def test_environment_key_is_used_when_config_is_empty(monkeypatch):
    assert clipcloud.get_api_key() == KEY
    config.app["clipcloud_api_key"] = ""
    assert not clipcloud.is_enabled()
    monkeypatch.setenv("CLIPCLOUD_API_KEY", "clip-from-env")
    assert clipcloud.get_api_key() == "clip-from-env"


@pytest.mark.parametrize(
    "aspect, style",
    [
        (VideoAspect.portrait, "FullHD-HQ-v"),
        (VideoAspect.landscape, "FullHD-HQ-h"),
        (VideoAspect.square, "HD-HQ"),
    ],
)
def test_default_style_matches_the_video_frame(aspect, style):
    assert clipcloud.style_for(aspect) == style


def test_configured_style_wins_and_unknown_style_is_rejected():
    config.app["clipcloud_style"] = "anime"
    assert clipcloud.style_for(VideoAspect.portrait) == "anime"
    config.app["clipcloud_style"] = "no-such-style"
    with pytest.raises(clipcloud.ClipCloudError, match="Unsupported ClipCloud style"):
        clipcloud.style_for(VideoAspect.portrait)


def test_direct_success_submits_once_polls_and_downloads(no_sleep):
    image = _webp_bytes()
    with (
        patch.object(clipcloud.requests, "post", return_value=ACCEPTED) as post,
        patch.object(
            clipcloud.requests, "get", side_effect=[IN_PROGRESS, FINISHED, _download(image)]
        ) as get,
    ):
        image_bytes, creation_id = clipcloud.generate_image(
            "  lighthouse at sunrise  ", VideoAspect.portrait
        )

    assert image_bytes == image
    assert creation_id == CREATION_ID
    assert post.call_count == 1
    assert post.call_args.args[0] == "https://clipcloud.clipai.pro/api/creation"
    assert post.call_args.kwargs["json"] == {
        "prompt": "lighthouse at sunrise",
        "styleName": "FullHD-HQ-v",
        "count": 1,
        "negative_prompt": clipcloud.DEFAULT_NEGATIVE_PROMPT,
    }
    headers = post.call_args.kwargs["headers"]
    assert headers["Authorization"] == f"Bearer {KEY}"
    assert headers["User-Agent"] == "MoneyPrinterTurbo-clipcloud/1.0"
    assert post.call_args.kwargs["allow_redirects"] is False
    status_url = f"https://clipcloud.clipai.pro/api/creation/{CREATION_ID}"
    assert [call.args[0] for call in get.call_args_list] == [status_url, status_url, IMAGE_URL]
    # The temporary image link needs no key.
    assert "Authorization" not in get.call_args_list[2].kwargs["headers"]


def test_partly_censored_result_uses_the_image_that_was_made(no_sleep):
    partial = _response(
        {"success": True, "creation_id": CREATION_ID, "censored": 1, "results": [IMAGE_URL]}
    )
    with (
        patch.object(clipcloud.requests, "post", return_value=ACCEPTED),
        patch.object(clipcloud.requests, "get", side_effect=[partial, _download(b"img")]),
    ):
        image_bytes, creation_id = clipcloud.generate_image("lake", VideoAspect.portrait)
    assert image_bytes == b"img"
    assert creation_id == CREATION_ID


@pytest.mark.parametrize(
    "answer", [LIVE_BLOCK, BLOCKED, {**BLOCKED, "status": "failed", "results": []}]
)
def test_fully_censored_result_skips_the_segment_without_a_new_order(no_sleep, answer):
    censored = _response(answer)
    with (
        patch.object(clipcloud.requests, "post", return_value=ACCEPTED) as post,
        patch.object(clipcloud.requests, "get", return_value=censored) as get,
    ):
        image_bytes, creation_id = clipcloud.generate_image("lake", VideoAspect.portrait)
    assert image_bytes is None
    assert creation_id == CREATION_ID
    assert post.call_count == 1
    assert get.call_count == 1


@pytest.mark.parametrize("status", ["processing", "in_progress", "running", "finalizing"])
def test_active_status_wins_over_success_false(no_sleep, status):
    conflicting = _response({**BLOCKED, "status": status, "results": []})
    with (
        patch.object(clipcloud.requests, "post", return_value=ACCEPTED) as post,
        patch.object(
            clipcloud.requests, "get", side_effect=[conflicting, FINISHED, _download(b"img")]
        ),
    ):
        assert clipcloud.generate_image("lake", VideoAspect.portrait) == (b"img", CREATION_ID)
    assert post.call_count == 1


@pytest.mark.parametrize(
    "answer",
    [
        {"success": False, "message": "Error"},
        {"success": False, "status": "failed", "censored": 0},
        {**BLOCKED, "cost": 3.4},
        {**BLOCKED, "free_cost": 1},
        {**BLOCKED, "cost": None, "free_cost": None},
        {**BLOCKED, "free_cost": None},
        {**BLOCKED, "cost": False},
        {**BLOCKED, "censored": True},
        {**BLOCKED, "success": True, "results": []},
        {**LIVE_BLOCK, "cost": 0},
        {**LIVE_BLOCK, "cost": None},
        {**LIVE_BLOCK, "status": "failed"},
        {**LIVE_BLOCK, "results": []},
        {**LIVE_BLOCK, "censored": 0},
        {"success": True, "results": []},
        {"success": True, "status": "done"},
    ],
)
def test_result_without_a_confirmed_refusal_is_unconfirmed(no_sleep, answer):
    with (
        patch.object(clipcloud.requests, "post", return_value=ACCEPTED) as post,
        patch.object(clipcloud.requests, "get", return_value=_response(answer)),
    ):
        with pytest.raises(clipcloud.ClipCloudUnconfirmedTaskError) as raised:
            clipcloud.generate_image("lake", VideoAspect.portrait)
    assert raised.value.task_id == CREATION_ID
    assert post.call_count == 1


@pytest.mark.parametrize("status_code", [200, 307, 400, 408, 500])
def test_failed_submission_with_a_creation_id_keeps_it(status_code):
    refused = _response(
        {"success": False, "creation_id": CREATION_ID},
        status_code,
        headers={"Location": "https://x.example"},
    )
    with patch.object(clipcloud.requests, "post", return_value=refused) as post:
        with pytest.raises(clipcloud.ClipCloudUnconfirmedTaskError) as raised:
            clipcloud.generate_image("lake", VideoAspect.portrait)
    assert raised.value.task_id == CREATION_ID
    assert CREATION_ID in str(raised.value)
    assert post.call_count == 1
    assert post.call_args.kwargs["allow_redirects"] is False


def test_timeout_stops_with_the_creation_id_and_never_resubmits(no_sleep):
    config.app["clipcloud_run_timeout"] = 60
    clock = iter(range(0, 10_000, 25))
    with (
        patch.object(clipcloud.time, "monotonic", side_effect=lambda: next(clock)),
        patch.object(clipcloud.requests, "post", return_value=ACCEPTED) as post,
        patch.object(clipcloud.requests, "get", return_value=IN_PROGRESS),
    ):
        with pytest.raises(clipcloud.ClipCloudUnconfirmedTaskError) as raised:
            clipcloud.generate_image("lake", VideoAspect.portrait)
    assert raised.value.task_id == CREATION_ID
    assert "clipcloud_run_timeout" in str(raised.value)
    assert post.call_count == 1


def test_last_check_is_made_when_the_time_is_up():
    config.app.update({"clipcloud_run_timeout": 60, "clipcloud_poll_interval": 60})
    now = [0.0]
    with (
        patch.object(clipcloud.time, "monotonic", side_effect=lambda: now[0]),
        patch.object(
            clipcloud.time, "sleep", side_effect=lambda delay: now.__setitem__(0, now[0] + delay)
        ),
        patch.object(clipcloud.requests, "post", return_value=ACCEPTED),
        patch.object(clipcloud.requests, "get", side_effect=[FINISHED, _download(b"img")]),
    ):
        assert clipcloud.generate_image("lake", VideoAspect.portrait)[0] == b"img"
    assert now[0] == 60


def test_result_of_another_generation_is_not_used(no_sleep):
    other = _response({"success": True, "creation_id": "other-id", "results": [IMAGE_URL]})
    with (
        patch.object(clipcloud.requests, "post", return_value=ACCEPTED) as post,
        patch.object(clipcloud.requests, "get", return_value=other) as get,
    ):
        with pytest.raises(clipcloud.ClipCloudUnconfirmedTaskError) as raised:
            clipcloud.generate_image("lake", VideoAspect.portrait)
    assert raised.value.task_id == CREATION_ID
    assert post.call_count == 1
    assert get.call_count == 1


def test_empty_balance_stops_with_a_top_up_hint():
    no_balance = _response(
        {"success": False, "message": "Not enough free generations left"}, status_code=400
    )
    with patch.object(clipcloud.requests, "post", return_value=no_balance) as post:
        with pytest.raises(clipcloud.ClipCloudBalanceError, match="top up"):
            clipcloud.generate_image("lake", VideoAspect.portrait)
    assert post.call_count == 1


@pytest.mark.parametrize(
    "response, status_code",
    [
        ({"success": False, "message": "Invalid API Key"}, 401),
        ({"success": False, "message": "Forbidden"}, 403),
    ],
)
def test_rejected_key_says_which_key_to_check(response, status_code):
    with patch.object(
        clipcloud.requests, "post", return_value=_response(response, status_code)
    ):
        with pytest.raises(clipcloud.ClipCloudError, match="check the key"):
            clipcloud.generate_image("lake", VideoAspect.portrait)


@pytest.mark.parametrize(
    "side_effect, response",
    [
        (requests.exceptions.ReadTimeout("slow"), None),
        (None, _response({"success": False}, status_code=502)),
        (None, _response({"success": False, "message": "Request Timeout"}, status_code=408)),
        (None, _response({}, status_code=307, headers={"Location": "https://x.example"})),
        (None, _response({"success": True})),
    ],
)
def test_ambiguous_submission_is_unconfirmed_and_not_sent_again(side_effect, response):
    with patch.object(
        clipcloud.requests, "post", side_effect=side_effect, return_value=response
    ) as post:
        with pytest.raises(clipcloud.ClipCloudUnconfirmedTaskError):
            clipcloud.generate_image("lake", VideoAspect.portrait)
    assert post.call_count == 1


@pytest.mark.parametrize("status_code, error", [(429, "busy"), (503, "may already exist")])
def test_busy_answer_is_not_sent_again(no_sleep, status_code, error):
    busy = _response({"success": False}, status_code, headers={"Retry-After": "7"})
    with patch.object(clipcloud.requests, "post", return_value=busy) as post:
        with pytest.raises(clipcloud.ClipCloudError, match=error):
            clipcloud.generate_image("lake", VideoAspect.portrait)
    assert post.call_count == 1
    no_sleep.assert_not_called()


def test_explicit_refusal_in_a_200_answer_is_a_plain_error():
    refused = _response({"success": False, "message": "Prompt is too long"})
    with patch.object(clipcloud.requests, "post", return_value=refused) as post:
        with pytest.raises(clipcloud.ClipCloudError, match="Prompt is too long") as raised:
            clipcloud.generate_image("lake", VideoAspect.portrait)
    assert not isinstance(raised.value, clipcloud.ClipCloudUnconfirmedTaskError)
    assert post.call_count == 1


def test_transient_status_errors_retry_the_same_generation(no_sleep):
    def unreadable():
        raise requests.exceptions.JSONDecodeError("not JSON", "", 0)

    with (
        patch.object(clipcloud.requests, "post", return_value=ACCEPTED) as post,
        patch.object(
            clipcloud.requests,
            "get",
            side_effect=[
                requests.exceptions.ConnectionError("reset"),
                _response({}, status_code=408),
                _response({}, status_code=520),
                SimpleNamespace(status_code=200, headers={}, json=unreadable),
                _response(None),
                FINISHED,
                _download(b"img"),
            ],
        ),
    ):
        assert clipcloud.generate_image("lake", VideoAspect.portrait)[0] == b"img"
    assert post.call_count == 1


def test_status_checks_stop_after_repeated_errors_and_keep_the_id(no_sleep):
    with (
        patch.object(clipcloud.requests, "post", return_value=ACCEPTED) as post,
        patch.object(clipcloud.requests, "get", return_value=_response({}, 500)) as get,
    ):
        with pytest.raises(clipcloud.ClipCloudUnconfirmedTaskError, match="HTTP 500") as raised:
            clipcloud.generate_image("lake", VideoAspect.portrait)
    assert raised.value.task_id == CREATION_ID
    assert post.call_count == 1
    assert get.call_count == clipcloud.MAX_POLL_RETRIES + 1


def test_download_retries_the_same_link_then_fails_with_the_creation_id(no_sleep):
    with (
        patch.object(clipcloud.requests, "post", return_value=ACCEPTED),
        patch.object(
            clipcloud.requests,
            "get",
            side_effect=[FINISHED] + [_download(b"", 404)] * clipcloud.IMAGE_DOWNLOAD_ATTEMPTS,
        ) as get,
    ):
        with pytest.raises(clipcloud.ClipCloudError) as raised:
            clipcloud.generate_image("lake", VideoAspect.portrait)
    assert raised.value.task_id == CREATION_ID
    assert {call.args[0] for call in get.call_args_list[1:]} == {IMAGE_URL}


@pytest.mark.parametrize("balance, paid", [(40, True), (0, False), (None, None)])
def test_direct_price_check_is_free_and_reports_what_the_key_pays_with(balance, paid):
    with (
        patch.object(
            clipcloud.requests, "post", return_value=_response({"success": True, "cost": 3})
        ) as post,
        patch.object(
            clipcloud.requests,
            "get",
            return_value=_response({"success": True, "balance": balance, "free_balance": 25}),
        ),
    ):
        price = clipcloud.quote_price("FullHD-HQ-v")
    assert post.call_args.kwargs["json"]["check_cost"] is True
    assert price == {
        "style": "FullHD-HQ-v",
        "usd_per_image": 0.0075,
        "has_paid_balance": paid,
        "free_images_left": 25,
    }


def test_material_generator_saves_an_image_with_its_creation_id(tmp_path):
    with patch.object(
        clipcloud, "generate_image", return_value=(_webp_bytes(64, 96), CREATION_ID)
    ):
        items = image.generate_images_clipcloud(
            "lake", 4, VideoAspect.portrait, save_dir=str(tmp_path)
        )
    assert len(items) == 1
    item = items[0]
    assert item.provider == "clipcloud_image"
    assert item.duration == 4
    assert item.source_info["asset_id"] == CREATION_ID
    assert item.source_info["rendition"] == {"id": CREATION_ID, "width": 64, "height": 96}


def test_material_generator_skips_a_blocked_image(tmp_path):
    with patch.object(clipcloud, "generate_image", return_value=(None, CREATION_ID)):
        assert image.generate_images_clipcloud("a", 3, save_dir=str(tmp_path)) == []


def _run_materials_task(tmp_path, get_responses, submission=ACCEPTED):
    """Run the materials stage for three 2-second scenes with mocked HTTP."""
    params = VideoParams(
        video_subject="clipcloud images",
        video_source="clipcloud_image",
        video_clip_duration=2,
        match_materials_to_script=True,
    )
    state = sm.MemoryState()
    with (
        patch.object(task_service.sm, "state", state),
        patch.object(material.utils, "task_dir", return_value=str(tmp_path)),
        patch.object(image, "log_clipcloud_price"),
        patch.object(clipcloud.requests, "post", return_value=submission) as post,
        patch.object(clipcloud.requests, "get", side_effect=get_responses),
    ):
        result = task_service.get_video_materials("clip", params, ["one", "two", "three"], 2)
    return result, state.get_task("clip"), post


def test_undecodable_image_stops_after_one_order_and_keeps_the_id(no_sleep, tmp_path):
    result, task, post = _run_materials_task(tmp_path, [FINISHED, _download(b"not an image")])
    assert result is None
    assert post.call_count == 1
    assert task["clipcloud_creation_id"] == CREATION_ID


def test_conflicting_status_stops_after_one_order_and_keeps_the_id(no_sleep, tmp_path):
    config.app["clipcloud_run_timeout"] = 60
    conflicting = _response({"success": False, "status": "processing", "results": []})
    clock = iter(range(0, 10_000, 5))
    with patch.object(clipcloud.time, "monotonic", side_effect=lambda: next(clock)):
        result, task, post = _run_materials_task(tmp_path, repeat(conflicting))
    assert result is None
    assert post.call_count == 1
    assert task["clipcloud_creation_id"] == CREATION_ID


def test_block_with_an_unknown_charge_stops_after_one_order_and_keeps_the_id(no_sleep, tmp_path):
    unknown = {**BLOCKED, "status": "failed", "cost": None, "free_cost": None, "results": []}
    result, task, post = _run_materials_task(tmp_path, repeat(_response(unknown)))
    assert result is None
    assert post.call_count == 1
    assert task["clipcloud_creation_id"] == CREATION_ID


def test_active_block_is_polled_until_the_timeout_and_keeps_the_id(no_sleep, tmp_path):
    config.app["clipcloud_run_timeout"] = 60
    running = _response({**BLOCKED, "status": "running", "results": []})
    clock = iter(range(0, 10_000, 5))
    with patch.object(clipcloud.time, "monotonic", side_effect=lambda: next(clock)):
        result, task, post = _run_materials_task(tmp_path, repeat(running))
    assert result is None
    assert post.call_count == 1
    assert no_sleep.call_count > 1
    assert task["clipcloud_creation_id"] == CREATION_ID


def test_active_block_that_finishes_uses_the_first_image(no_sleep, tmp_path):
    running = _response({**BLOCKED, "status": "running", "results": []})
    with patch.object(material, "_render_openai_image_video", return_value="clip.mp4"):
        result, _, post = _run_materials_task(
            tmp_path, [running, FINISHED, _download(_webp_bytes())]
        )
    assert result == ["clip.mp4"]
    assert post.call_count == 1


@pytest.mark.parametrize("answer", [LIVE_BLOCK, BLOCKED])
def test_confirmed_unbilled_block_orders_only_the_next_term(no_sleep, tmp_path, answer):
    with patch.object(material, "_render_openai_image_video", return_value="clip.mp4"):
        result, _, post = _run_materials_task(
            tmp_path, [_response(answer), FINISHED, _download(_webp_bytes())]
        )
    assert result == ["clip.mp4"]
    assert [call.kwargs["json"]["prompt"] for call in post.call_args_list] == ["one", "two"]


def test_redirected_submission_is_not_followed_and_keeps_the_id(no_sleep, tmp_path):
    redirect = _response(
        {"creation_id": CREATION_ID}, 307, headers={"Location": "https://x.example"}
    )
    result, task, post = _run_materials_task(tmp_path, [], submission=redirect)
    assert result is None
    assert post.call_count == 1
    assert post.call_args.kwargs["allow_redirects"] is False
    assert task["clipcloud_creation_id"] == CREATION_ID


@pytest.mark.parametrize(
    "target, name, failure",
    [
        (image, "_save_openai_image_file", {"side_effect": OSError("disk full")}),
        (material, "_render_openai_image_video", {"return_value": ""}),
    ],
)
def test_local_failure_stops_after_one_order_and_keeps_the_id(
    no_sleep, tmp_path, target, name, failure
):
    with patch.object(target, name, **failure):
        result, task, post = _run_materials_task(
            tmp_path, [FINISHED, _download(_webp_bytes())]
        )
    assert result is None
    assert post.call_count == 1
    assert task["clipcloud_creation_id"] == CREATION_ID


def test_on_demand_images_skip_blocked_segment_and_stop_when_covered(tmp_path):
    item = MaterialInfo(provider="clipcloud_image", url=str(tmp_path / "scene.png"), duration=3)
    with (
        patch.object(image, "log_clipcloud_price") as log_price,
        patch.object(
            image, "generate_images_clipcloud", side_effect=[[], [item], [item]]
        ) as generate,
        patch.object(video, "render_image_zoom_video", return_value="clip.mp4"),
        patch.object(material, "_persist_material_sources"),
    ):
        paths = material.download_videos(
            "clipcloud-images",
            ["blocked", "second", "third", "unused"],
            source="clipcloud_image",
            audio_duration=6,
            max_clip_duration=3,
        )
    assert paths == ["clip.mp4", "clip.mp4"]
    assert generate.call_count == 3
    log_price.assert_called_once()


def test_on_demand_images_stop_on_unconfirmed_request():
    failure = clipcloud.ClipCloudUnconfirmedTaskError("unknown", task_id=CREATION_ID)
    with (
        patch.object(image, "log_clipcloud_price"),
        patch.object(clipcloud, "generate_image", side_effect=failure) as generate,
        patch.object(material, "_persist_material_sources") as persist,
    ):
        with pytest.raises(image.ClipCloudImageMaterialError) as raised:
            material.download_videos(
                "clipcloud-images",
                ["one", "two"],
                source="clipcloud_image",
                audio_duration=6,
                max_clip_duration=3,
            )
    assert raised.value.task_id == CREATION_ID
    assert generate.call_count == 1
    persist.assert_called_once()


def test_price_log_never_blocks_generation():
    with patch.object(
        clipcloud, "quote_price", side_effect=clipcloud.ClipCloudError("offline")
    ):
        image.log_clipcloud_price(VideoAspect.portrait)


def test_task_preflight_rejects_missing_key_before_script_generation():
    config.app["clipcloud_api_key"] = ""
    params = VideoParams(video_subject="clipcloud images", video_source="clipcloud_image")
    with (
        patch.object(task_service.sm, "state", sm.MemoryState()),
        patch.object(task_service, "generate_script") as generate_script,
    ):
        result = task_service.start("clipcloud-preflight", params, stop_at="materials")
    assert result["failed_stage"] == "preflight"
    assert "ClipCloud" in result["error"]
    generate_script.assert_not_called()


def test_task_preflight_rejects_unknown_style():
    config.app["clipcloud_style"] = "no-such-style"
    params = VideoParams(video_subject="clipcloud images", video_source="clipcloud_image")
    with (
        patch.object(task_service.sm, "state", sm.MemoryState()),
        patch.object(task_service, "generate_script") as generate_script,
    ):
        result = task_service.start("clipcloud-style", params, stop_at="materials")
    assert result["failed_stage"] == "preflight"
    assert "no-such-style" in result["error"]
    generate_script.assert_not_called()


def test_failed_task_keeps_the_creation_id():
    failure = image.ClipCloudImageMaterialError("still not ready", task_id=CREATION_ID)
    params = VideoParams(video_subject="clipcloud images", video_source="clipcloud_image")
    state = sm.MemoryState()
    with (
        patch.object(task_service.sm, "state", state),
        patch.object(task_service.material, "download_videos", side_effect=failure),
    ):
        result = task_service.get_video_materials("clipcloud-id", params, ["lake"], 3)
    assert result is None
    assert state.get_task("clipcloud-id")["clipcloud_creation_id"] == CREATION_ID


def test_cli_requires_explicit_charge_confirmation():
    with pytest.raises(SystemExit) as raised:
        cli.parse_args(["--video-subject", "test", "--video-source", "clipcloud_image"])
    assert raised.value.code == 2
    args = cli.parse_args(
        [
            "--video-subject",
            "test",
            "--video-source",
            "clipcloud_image",
            "--confirm-clipcloud-charge",
        ]
    )
    assert cli.build_video_params(args).video_source == "clipcloud_image"


def test_cli_batch_requires_explicit_charge_confirmation(tmp_path):
    manifest = tmp_path / "batch.json"
    manifest.write_text('[{"video_subject": "Coffee", "video_source": "clipcloud_image"}]')
    batch = ["--batch-file", str(manifest)]
    with pytest.raises(ValueError, match="--confirm-clipcloud-charge"):
        cli._build_batch_tasks(cli.parse_args(batch))
    tasks = cli._build_batch_tasks(cli.parse_args([*batch, "--confirm-clipcloud-charge"]))
    assert [task.video_source for task in tasks] == ["clipcloud_image"]


def test_api_requires_explicit_charge_confirmation_before_queuing(monkeypatch):
    from fastapi.testclient import TestClient

    from app import asgi
    from app.controllers.v1 import video as video_controller

    monkeypatch.setitem(config.app, "api_key", "")
    client = TestClient(asgi.app)
    body = {
        "video_subject": "Coffee",
        "video_source": "clipcloud_image",
        "subtitle_enabled": False,
    }
    with (
        patch.object(video_controller.sm.state, "update_task"),
        patch.object(video_controller.task_manager, "add_task") as add_task,
    ):
        assert client.post("/api/v1/videos", json=body).status_code == 400
        add_task.assert_not_called()
        response = client.post(
            "/api/v1/videos", json={**body, "confirm_clipcloud_charge": True}
        )
    assert response.status_code == 200
    queued = add_task.call_args.kwargs["params"]
    assert "confirm_clipcloud_charge" not in queued.model_dump()


@pytest.mark.parametrize("changed", [{}, {"clipcloud_api_key": "other"}, {"clipcloud_style": "anime"}])
def test_queued_task_keeps_the_confirmed_key_and_style(changed):
    from app.services import webui_task

    params = VideoParams(video_subject="Coffee", video_source="clipcloud_image")
    signature = webui_task.material_billing.charge_signature("clipcloud_image")
    config.app.update(changed)
    with (
        patch.object(webui_task.tm, "start", return_value={"started": True}) as start,
        patch.object(webui_task.tm, "_mark_task_failed", return_value={}) as fail,
    ):
        webui_task._run_generation(
            "clipcloud-queue", params, capture_logs=False, material_charge_signature=signature
        )
    assert start.called is not bool(changed)
    assert fail.called is bool(changed)
