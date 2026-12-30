"""The Rizamo part of Settings > Auto-Publish."""

from pathlib import Path
from unittest.mock import patch

import pytest
from streamlit.testing.v1 import AppTest

from app.config import config
from app.services import rizamo
from webui.settings import transfer


WEBUI_MAIN = Path(__file__).parent.parent.parent / "webui" / "Main.py"


def _by_key(elements, key):
    return next(item for item in elements if item.key == key)


@pytest.fixture
def settings_app():
    values = dict(config.app, rizamo_enabled=False, rizamo_api_key="riz_test_not_a_real_key",
                  rizamo_accounts=["instagram/cafe"], rizamo_auto_upload=False)
    with patch.object(config, "app", values), patch.object(config, "try_save_config", return_value=True):
        app = AppTest.from_file(str(WEBUI_MAIN), default_timeout=60).run()
        app.session_state["settings_dialog_open"] = True
        app.session_state["settings_dialog_target_tab"] = "publish"
        yield app, values


def test_opening_settings_changes_nothing_and_calls_nobody(settings_app):
    app, values = settings_app
    before = dict(values)
    with patch.object(rizamo.requests, "request") as request:
        app.run()
    assert not app.exception
    request.assert_not_called()
    assert {k: v for k, v in values.items() if k.startswith("rizamo_")} == {
        k: v for k, v in before.items() if k.startswith("rizamo_")
    }


def test_enable_and_auto_publish_are_separate(settings_app):
    app, values = settings_app
    app.run()
    _by_key(app.checkbox, "rizamo_enabled_checkbox").set_value(True)
    app.run()
    assert values["rizamo_enabled"] is True
    assert values["rizamo_auto_upload"] is False


def test_loaded_accounts_can_be_chosen(settings_app):
    app, values = settings_app
    app.run()
    accounts = [{"entry": "instagram/cafe", "profileId": "p1"}, {"entry": "tiktok/cafe", "profileId": "p2"}]
    with patch.object(rizamo.RizamoService, "list_accounts", return_value=accounts):
        _by_key(app.button, "rizamo_load_accounts_button").click()
        app.run()
    picker = _by_key(app.multiselect, "rizamo_accounts_input")
    assert picker.options == ["Instagram · cafe", "TikTok · cafe"]
    assert not app.warning
    picker.set_value(["instagram/cafe", "tiktok/cafe"])
    app.run()
    assert not app.exception
    assert values["rizamo_accounts"] == ["instagram/cafe", "tiktok/cafe"]
    assert any("profile" in item.value.lower() for item in app.warning)


def test_a_refused_key_shows_the_reason(settings_app):
    app, _ = settings_app
    app.run()
    with patch.object(rizamo.RizamoService, "list_accounts", side_effect=rizamo.RizamoError("Rizamo rejected the API key")):
        _by_key(app.button, "rizamo_load_accounts_button").click()
        app.run()
    assert any("Rizamo rejected the API key" in item.value for item in app.error)


def test_key_backup_keeps_the_accounts():
    backup = transfer._collect_key_backup({"app": {"rizamo_api_key": "k", "rizamo_accounts": ["tiktok/cafe"], "rizamo_enabled": True}})
    assert backup == {"app": {"rizamo_api_key": "k", "rizamo_accounts": ["tiktok/cafe"]}}
