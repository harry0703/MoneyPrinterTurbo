from pathlib import Path
from unittest.mock import patch

from streamlit.testing.v1 import AppTest

from app.config import config
from app.services import clipcloud


ROOT_DIR = Path(__file__).parent.parent.parent
WEBUI_MAIN = ROOT_DIR / "webui" / "Main.py"
PRICE = {
    "style": "FullHD-HQ-v",
    "usd_per_image": 0.0075,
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
