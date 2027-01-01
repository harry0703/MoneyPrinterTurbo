import pytest
from streamlit.testing.v1 import AppTest

from app.config import config


def _subtitle_panel(font_dir):
    import streamlit as st

    from app.models.schema import VideoParams
    from webui.features.subtitle.panel import render_subtitle_settings

    st.session_state["ui_language"] = "en"
    params = VideoParams(video_subject="", custom_position=70.0)
    render_subtitle_settings(st.container(), params, tr=str, font_dir=font_dir)
    st.session_state["task_position"] = params.custom_position


@pytest.fixture
def position_app(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "ui", {"custom_position": 70.0})
    app = AppTest.from_function(_subtitle_panel, args=(str(tmp_path),), default_timeout=60)
    app.run()
    app.selectbox(key="subtitle_position_select_en").set_value("custom").run()
    return app


@pytest.mark.parametrize("invalid", ["-1", "101", "nan", "4x"])
def test_invalid_position_keeps_last_valid_value_for_task_and_settings(position_app, invalid):
    app = position_app
    app.text_input(key="custom_position_input").set_value("42.5").run()
    assert not app.exception and not app.error
    assert app.session_state["task_position"] == config.ui["custom_position"] == 42.5

    app.text_input(key="custom_position_input").set_value(invalid).run()
    assert not app.exception and app.error
    assert app.session_state["task_position"] == config.ui["custom_position"] == 42.5

    app.text_input(key="custom_position_input").set_value("0").run()
    assert not app.exception and not app.error
    assert app.session_state["task_position"] == config.ui["custom_position"] == 0.0


def test_invalid_position_keeps_pending_edit_while_config_is_locked(position_app, monkeypatch):
    app = position_app
    monkeypatch.setattr(config, "save_config", lambda: None)
    # Releasing the lock flushes pending edits here. Avoid a second flush
    # thread racing the next test for the same global lock.
    monkeypatch.setattr(config, "_schedule_deferred_config_flush", lambda: None)

    # Streamlit runs the panel in a separate thread, as it would during a task.
    with config.runtime_config_lock():
        app.text_input(key="custom_position_input").set_value("42.5").run()
        assert not app.exception and not app.error
        assert config.ui["custom_position"] == 70.0
        assert config.snapshot_config_with_pending(config.ui)["custom_position"] == 42.5

        app.text_input(key="custom_position_input").set_value("101").run()
        assert not app.exception and app.error
        assert app.session_state["task_position"] == 42.5

    assert config.ui["custom_position"] == 42.5
