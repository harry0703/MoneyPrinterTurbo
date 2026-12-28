from pathlib import Path
from unittest.mock import patch

from streamlit.testing.v1 import AppTest

from app.config import config

WEBUI_MAIN = Path(__file__).parent.parent.parent / "webui" / "Main.py"


def _widgets(elements, key):
    return [e for e in elements if str(getattr(e, "key", "")).startswith(key)]


def _open_publish_settings():
    app = AppTest.from_file(str(WEBUI_MAIN), default_timeout=60).run()
    app.session_state["settings_dialog_open"] = True
    app.session_state["settings_dialog_target_tab"] = "publish"
    app.run()
    assert not app.exception
    return app


def _without_supabird():
    return {k: v for k, v in config.app.items() if not k.startswith("supabird_")}


def test_supabird_is_off_and_saves_drafts_by_default():
    values = _without_supabird()
    with patch.object(config, "app", values), patch.object(
        config, "try_save_config", return_value=True
    ):
        app = _open_publish_settings()

        assert _widgets(app.checkbox, "supabird_enabled_checkbox")[0].value is False
        assert _widgets(app.checkbox, "supabird_auto_upload_checkbox")[0].value is False
        assert _widgets(app.multiselect, "supabird_networks")[0].value == ["x"]
        assert _widgets(app.selectbox, "supabird_publish_mode")[0].value == "draft"
        assert not _widgets(app.selectbox, "supabird_tiktok_privacy")
        assert not values.get("supabird_enabled")
        assert not values.get("supabird_auto_upload")


def test_scheduling_to_tiktok_asks_without_choosing_for_the_user():
    values = dict(
        _without_supabird(),
        supabird_networks=["tiktok"],
        supabird_publish_mode="next_slot",
    )
    with patch.object(config, "app", values), patch.object(
        config, "try_save_config", return_value=True
    ):
        app = _open_publish_settings()

        privacy = _widgets(app.selectbox, "supabird_tiktok_privacy")[0]
        assert privacy.value is None
        consent = _widgets(app.checkbox, "supabird_tiktok_music_consent")[0]
        assert consent.value is False

        privacy.set_value("SELF_ONLY")
        app.run()
        _widgets(app.checkbox, "supabird_tiktok_music_consent")[0].check()
        app.run()
        assert values["supabird_tiktok_privacy"] == "SELF_ONLY"
        assert values["supabird_tiktok_music_consent"] is True
