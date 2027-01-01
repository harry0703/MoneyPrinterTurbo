from unittest.mock import patch
from pathlib import Path
from streamlit.testing.v1 import AppTest
import pytest

from app.config import config

ROOT_DIR = Path(__file__).parent.parent.parent
WEBUI_MAIN = ROOT_DIR / "webui" / "Main.py"

def _widget_by_key(elements, key):
    return next(
        item
        for item in elements
        if str(getattr(item, "key", "")) == key
        or str(getattr(item, "key", "")).startswith(f"{key}_")
    )


def test_webui_upload_post_setup_guide_links_to_required_pages():
    # 首次使用自动发布时，API Key 和发布用户需要在 Upload-Post 的不同页面
    # 分别配置。这里锁定两个精确入口，避免后续文案调整后再次退化成无法点击的
    # 泛化提示，导致用户误把登录邮箱当作发布用户名称。
    with patch.object(config, "try_save_config", return_value=True):
        app = AppTest.from_file(str(WEBUI_MAIN), default_timeout=60)
        app.run()
        app.session_state["settings_dialog_open"] = True
        app.session_state["settings_dialog_target_tab"] = "publish"
        app.run()

        setup_guides = [
            item
            for item in app.markdown
            if "https://app.upload-post.com/api-keys" in item.value
        ]
        assert len(setup_guides) == 2
        assert all("https://app.upload-post.com/manage-users" in item.value for item in setup_guides)
        assert any(
            "Username" in item.value and "https://app.upload-post.com/manage-users" in item.value
            for item in app.caption
        )


def test_webui_upload_post_checkboxes_stay_decoupled():
    # enabled=True / auto_upload=False is a deliberate split: an external
    # pipeline may call Upload-Post while auto-publish stays off. Opening the
    # settings dialog must not rewrite either key, and each checkbox must
    # reflect and write only its own key.
    test_app_config = dict(
        config.app,
        upload_post_enabled=True,
        upload_post_auto_upload=False
    )

    with (
        patch.object(config, "app", test_app_config),
        patch.object(config, "try_save_config", return_value=True),
    ):
        app = AppTest.from_file(str(WEBUI_MAIN), default_timeout=60)
        app.run()
        app.session_state["settings_dialog_open"] = True
        app.session_state["settings_dialog_target_tab"] = "publish"
        app.run()

        enabled_box = _widget_by_key(app.checkbox, "upload_post_enabled_checkbox")
        auto_box = _widget_by_key(app.checkbox, "upload_post_auto_upload_checkbox")
        assert enabled_box.value is True
        assert auto_box.value is False

        # Merely rendering the dialog must not have rewritten the split config
        assert config.app["upload_post_enabled"] is True
        assert config.app["upload_post_auto_upload"] is False

        # Toggling auto_upload on must leave enabled untouched
        auto_box.set_value(True)
        app.run()
        assert config.app["upload_post_enabled"] is True
        assert config.app["upload_post_auto_upload"] is True

def test_webui_upload_post_youtube_privacy_fallback_to_public():
    # If the config somehow contains an invalid YouTube privacy value (e.g. "draft"),
    # it should not crash the UI and should silently fallback to "public".
    test_app_config = dict(
        config.app,
        upload_post_platforms=["youtube"],
        upload_post_youtube_privacy_status="draft"
    )

    with (
        patch.object(config, "app", test_app_config),
        patch.object(config, "try_save_config", return_value=True),
    ):
        app = AppTest.from_file(str(WEBUI_MAIN), default_timeout=60)
        app.run()
        app.session_state["settings_dialog_open"] = True
        app.session_state["settings_dialog_target_tab"] = "publish"
        app.run()

        # The selectbox should be rendered and its value should fallback to "public"
        yt_privacy_selectbox = _widget_by_key(app.selectbox, "upload_post_youtube_privacy_status_selectbox")
        assert yt_privacy_selectbox.value == "public"


@pytest.mark.parametrize("saved", [False, True, "false"])
def test_youtube_audience_selection_persists_on_first_change(saved):
    """真实运行 Streamlit 控件，验证布尔值、非法配置及第一次切换的持久化。"""
    values = dict(config.app, upload_post_platforms=["youtube"],
                  upload_post_youtube_made_for_kids=saved)
    with patch.object(config, "app", values), patch.object(config, "try_save_config", return_value=True):
        app = AppTest.from_file(str(WEBUI_MAIN), default_timeout=60).run()
        app.session_state["settings_dialog_open"] = True
        app.session_state["settings_dialog_target_tab"] = "publish"
        app.run()
        assert not app.exception
        selector = _widget_by_key(app.selectbox, "upload_post_youtube_made_for_kids_selectbox")
        assert selector.value is (saved if isinstance(saved, bool) else None)
        assert values["upload_post_youtube_made_for_kids"] == saved
        for value in (True, False):
            _widget_by_key(app.selectbox, "upload_post_youtube_made_for_kids_selectbox").set_value(value)
            app.run()
            assert not app.exception
            assert values["upload_post_youtube_made_for_kids"] is value


def test_youtube_audience_hidden_for_other_platforms():
    """不选择 YouTube 时不显示受众项，也不覆写已保存的声明。"""
    values = dict(config.app, upload_post_platforms=["tiktok", "instagram"],
                  upload_post_youtube_made_for_kids=True)
    with patch.object(config, "app", values), patch.object(config, "try_save_config", return_value=True):
        app = AppTest.from_file(str(WEBUI_MAIN), default_timeout=60).run()
        app.session_state["settings_dialog_open"] = True
        app.session_state["settings_dialog_target_tab"] = "publish"
        app.run()
        assert not app.exception
        assert not any(item.key == "upload_post_youtube_made_for_kids_selectbox" for item in app.selectbox)
        assert values["upload_post_youtube_made_for_kids"] is True


def test_vicevox_settings_save_accounts_and_require_independent_opt_in():
    settings = dict(config.app, vicevox_enabled=False, vicevox_auto_upload=False,
                    vicevox_account_ids=[])
    with (
        patch.object(config, "app", settings),
        patch.object(config, "try_save_config", return_value=True),
    ):
        app = AppTest.from_file(str(WEBUI_MAIN), default_timeout=60).run()
        app.session_state["settings_dialog_open"] = True
        app.session_state["settings_dialog_target_tab"] = "publish"
        app.run()
        app.checkbox(key="vicevox_enabled_input").check().run()
        app.text_input(key="vicevox_account_ids_input").set_value("first, second,first").run()
        assert not app.exception
        assert settings["vicevox_account_ids"] == ["first", "second"]
        assert settings["vicevox_enabled"] is True
        assert settings["vicevox_auto_upload"] is False


@pytest.mark.parametrize("extra", ["facebook", "youtube_shorts"])
def test_saved_platform_outside_the_default_options_keeps_working(extra):
    """The publisher accepts more names than the page offers; a saved one must not break it."""
    saved = ["tiktok", extra]
    values = dict(config.app, upload_post_platforms=list(saved))
    with patch.object(config, "app", values), patch.object(config, "try_save_config", return_value=True):
        app = AppTest.from_file(str(WEBUI_MAIN), default_timeout=60).run()
        app.session_state["settings_dialog_open"] = True
        app.session_state["settings_dialog_target_tab"] = "publish"
        app.run()
        assert not app.exception
        platforms = _widget_by_key(app.multiselect, "upload_post_platforms_multiselect")
        assert platforms.value == saved
        assert platforms.options == ["tiktok", "instagram", "youtube", extra]
        # Opening the page must not rewrite the saved list.
        assert values["upload_post_platforms"] == saved
        # The YouTube settings also apply to names such as "youtube_shorts".
        shows_youtube = any(
            item.key == "upload_post_youtube_privacy_status_selectbox"
            for item in app.selectbox
        )
        assert shows_youtube is extra.startswith("youtube")

        platforms.set_value(["tiktok", "instagram"])
        app.run()
        assert not app.exception
        assert values["upload_post_platforms"] == ["tiktok", "instagram"]


def test_saved_platform_written_as_a_string_is_not_split_into_letters():
    values = dict(config.app, upload_post_platforms="youtube")
    with patch.object(config, "app", values), patch.object(config, "try_save_config", return_value=True):
        app = AppTest.from_file(str(WEBUI_MAIN), default_timeout=60).run()
        app.session_state["settings_dialog_open"] = True
        app.session_state["settings_dialog_target_tab"] = "publish"
        app.run()
        assert not app.exception
        platforms = _widget_by_key(app.multiselect, "upload_post_platforms_multiselect")
        assert platforms.options == ["tiktok", "instagram", "youtube"]
        assert platforms.value == ["youtube"]
