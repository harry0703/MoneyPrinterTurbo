from contextlib import contextmanager
from pathlib import Path
from unittest.mock import patch

import pytest
from streamlit.testing.v1 import AppTest

from app.config import config
from app.services import clipcloud


ROOT_DIR = Path(__file__).parent.parent.parent
WEBUI_MAIN = ROOT_DIR / "webui" / "Main.py"
PRICE = {
    "style": "FullHD-HQ-v",
    "usd_per_image": 0.0075,
    "has_paid_balance": False,
    "free_images_left": 25,
}


def _widget_by_key(elements, key):
    return next(
        item
        for item in elements
        if str(getattr(item, "key", "")) == key
        or str(getattr(item, "key", "")).startswith(f"{key}_")
    )


def test_clipcloud_source_shows_price_requires_confirmation_and_keeps_key_private():
    test_config = dict(
        config.app,
        llm_provider="openai",
        video_source="pexels",
        clipcloud_api_key="clip-secret",
    )
    with (
        patch.object(config, "app", test_config),
        patch.object(config, "ui", dict(config.ui, voice_mode="none")),
        patch.object(config, "try_save_config", return_value=True),
        patch.object(clipcloud, "quote_price", return_value=PRICE) as quote_price,
        patch("app.services.webui_task.submit_generation") as submit_generation,
    ):
        app = AppTest.from_file(str(WEBUI_MAIN), default_timeout=60)
        app.session_state["ui_language"] = "en"
        app.run()

        _widget_by_key(app.text_area, "video_subject").set_value("Lighthouses").run()
        _widget_by_key(app.text_area, "video_script").set_value(
            "Lighthouses guide ships home at night."
        ).run()
        _widget_by_key(app.text_area, "video_terms").set_value(
            "lighthouse at night, ship at sea"
        ).run()
        app.session_state["video_source_select_en"] = "clipcloud_image"
        app.run()

        notices = " ".join(str(item.value) for item in app.caption)
        assert "$0.0075 per image" in notices
        assert "Free images left today: 25" in notices
        # The free price check runs once and is cached for five minutes.
        app.run()
        assert quote_price.call_count == 1

        _widget_by_key(app.button, "generate_video_button").click().run()
        assert submit_generation.call_count == 0
        assert any("confirm" in str(item.value).lower() for item in app.error)

        _widget_by_key(app.checkbox, "clipcloud_image_confirm_charge").check().run()
        assert _widget_by_key(app.checkbox, "clipcloud_image_confirm_charge").value is True
        # Another style has another price, so it needs a new confirmation.
        test_config["clipcloud_style"] = "anime"
        app.run()
        assert _widget_by_key(app.checkbox, "clipcloud_image_confirm_charge").value is False
        assert quote_price.call_args.args[0] == "anime"
        _widget_by_key(app.checkbox, "clipcloud_image_confirm_charge").check().run()
        _widget_by_key(app.button, "generate_video_button").click().run()

        assert submit_generation.call_count == 1
        submitted_params = submit_generation.call_args.kwargs["params"]
        assert submitted_params.video_source == "clipcloud_image"
        assert "clip-secret" not in submitted_params.model_dump_json()
        assert [str(item.value) for item in app.exception] == []


@contextmanager
def _clipcloud_app(*prices):
    """The WebUI with a script and ClipCloud selected; each price check takes one answer."""
    test_config = dict(
        config.app, llm_provider="openai", video_source="pexels", clipcloud_api_key="clip-secret"
    )
    with (
        patch.object(config, "app", test_config),
        patch.object(config, "ui", dict(config.ui, voice_mode="none")),
        patch.object(config, "try_save_config", return_value=True),
        patch.object(clipcloud, "quote_price", side_effect=prices) as quote_price,
        patch("app.services.webui_task.submit_generation") as submit_generation,
    ):
        app = AppTest.from_file(str(WEBUI_MAIN), default_timeout=60)
        app.session_state["ui_language"] = "en"
        app.run()
        _widget_by_key(app.text_area, "video_subject").set_value("Lighthouses").run()
        _widget_by_key(app.text_area, "video_script").set_value("Lighthouses guide ships.").run()
        app.session_state["video_source_select_en"] = "clipcloud_image"
        app.run()
        yield app, quote_price, submit_generation


def _confirm_box(app):
    return _widget_by_key(app.checkbox, "clipcloud_image_confirm_charge")


def _generate(app):
    _widget_by_key(app.button, "generate_video_button").click().run()


def _price(usd, free, paid=False):
    return dict(PRICE, usd_per_image=usd, free_images_left=free, has_paid_balance=paid)


@pytest.mark.parametrize(
    "confirmed, current",
    [
        (_price(0.0075, 1), _price(0.0150, 0)),
        (_price(0.0075, 1), _price(0.0150, 1)),
        (_price(0.0075, 1), _price(0.0075, 0)),
        (_price(0.0075, 1), _price(0.0075, None)),
        (_price(0.0075, 25), _price(0.0075, 25, paid=True)),
        (_price(0.0075, 25, paid=True), _price(0.0075, 3, paid=True)),
        (_price(0.0075, 1), clipcloud.ClipCloudError("offline")),
        (clipcloud.ClipCloudError("offline"), _price(0.0075, 25)),
    ],
)
def test_generate_rechecks_the_price_and_asks_again_when_it_is_worse(confirmed, current):
    with _clipcloud_app(confirmed, current, current) as (app, quote_price, submit_generation):
        _confirm_box(app).check().run()
        assert quote_price.call_count == 1

        # The cached price is still fresh, but the click checks it again.
        _generate(app)
        assert quote_price.call_count == 2
        assert submit_generation.call_count == 0
        assert _confirm_box(app).value is False
        assert any("confirm again" in str(item.value) for item in app.error)
        assert any("confirm again" in str(item.value) for item in app.warning)
        if isinstance(current, dict):
            assert any(
                f"${current['usd_per_image']:.4f} per image" in str(item.value)
                for item in app.caption
            )

        _confirm_box(app).check().run()
        assert not any("confirm again" in str(item.value) for item in app.warning)
        _generate(app)
        assert submit_generation.call_count == 1
        assert [str(item.value) for item in app.exception] == []


def test_expired_price_that_went_up_clears_the_confirmation_before_the_click():
    with _clipcloud_app(_price(0.0075, 1), _price(0.0150, 0)) as (app, _, submit_generation):
        _confirm_box(app).check().run()
        app.session_state["clipcloud_price"] = {
            **app.session_state["clipcloud_price"], "expires": 0,
        }
        app.run()
        assert _confirm_box(app).value is False
        assert submit_generation.call_count == 0


@pytest.mark.parametrize(
    "confirmed, current",
    [
        (_price(0.0075, 1), _price(0.0075, 1)),
        (_price(0.0075, 1), _price(0.0050, 1)),
        (_price(0.0075, 1), _price(0.0075, 25)),
        (_price(0.0075, 25, paid=True), _price(0.0075, 25, paid=True)),
        (_price(0.0075, 25, paid=True), _price(0.0075, 25)),
    ],
)
def test_same_or_better_price_keeps_the_confirmation(confirmed, current):
    with _clipcloud_app(confirmed, current) as (app, quote_price, submit_generation):
        _confirm_box(app).check().run()
        _generate(app)
        assert quote_price.call_count == 2
        assert submit_generation.call_count == 1


def test_paid_balance_is_shown_next_to_the_free_images():
    with _clipcloud_app(_price(0.0075, 25, paid=True)) as (app, _, _):
        notices = " ".join(str(item.value) for item in app.caption)
    assert "$0.0075 per image" in notices
    assert "Free images left today: 25" in notices
    assert "has a paid balance, which is used first" in notices


def test_clipcloud_source_without_a_key_asks_for_one():
    test_config = dict(config.app, llm_provider="openai", video_source="pexels")
    test_config["clipcloud_api_key"] = ""
    with (
        patch.dict("os.environ", {}, clear=False) as environment,
        patch.object(config, "app", test_config),
        patch.object(config, "ui", dict(config.ui, voice_mode="none")),
        patch.object(config, "try_save_config", return_value=True),
        patch("app.services.webui_task.submit_generation") as submit_generation,
    ):
        environment.pop("CLIPCLOUD_API_KEY", None)
        app = AppTest.from_file(str(WEBUI_MAIN), default_timeout=60)
        app.session_state["ui_language"] = "en"
        app.run()
        _widget_by_key(app.text_area, "video_subject").set_value("Lighthouses").run()
        _widget_by_key(app.text_area, "video_script").set_value("Lighthouses.").run()
        app.session_state["video_source_select_en"] = "clipcloud_image"
        app.run()
        _widget_by_key(app.button, "generate_video_button").click().run()

        assert submit_generation.call_count == 0
        assert any("ClipCloud API Key" in str(item.value) for item in app.error)
