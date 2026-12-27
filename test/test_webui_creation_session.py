"""The creation page initializes without overwriting state on rerun."""

from streamlit.testing.v1 import AppTest

from app.config import config


def _creation_session():
    import streamlit as st

    from webui.core.session import initialize_creation_session

    def recover():
        attempts = st.session_state.get("test_recovery_calls", 0) + 1
        st.session_state["test_recovery_calls"] = attempts
        return None if attempts == 1 else 0

    initialize_creation_session({"en": {}, "zh": {}}, recover_cross_posts=recover)


def test_startup_defaults_and_recovery_retry_do_not_overwrite_user_edits(monkeypatch):
    monkeypatch.setattr(config, "ui", {"language": "zh"})
    app = AppTest.from_function(_creation_session).run()
    assert not app.exception
    assert app.session_state["ui_language"] == "zh"
    assert app.session_state["video_script"] == ""
    assert app.session_state["test_recovery_calls"] == 1
    assert "cross_post_recovery_checked" not in app.session_state

    app.session_state["video_script"] = "Keep this draft."
    app.session_state["ui_language"] = "en"
    app.run().run()
    assert not app.exception
    assert app.session_state["video_script"] == "Keep this draft."
    assert app.session_state["ui_language"] == "en"
    assert app.session_state["cross_post_recovery_checked"] is True
    assert app.session_state["test_recovery_calls"] == 2


def _show_translations():
    import streamlit as st

    from webui.core.session import session_translators

    tr, tr_optional = session_translators(
        {
            "en": {"Translation": {"title": "Video", "help": "English help"}},
            "zh": {"Translation": {"title": "视频", "help": ""}},
        }
    )
    st.session_state["ui_language"] = "zh"
    st.text(tr("title"))
    st.text(tr("unknown"))
    st.text(tr("help"))
    st.text(tr_optional("help", fallback_language="en"))
    st.text(tr_optional("unknown", fallback_language="en"))
    st.session_state["ui_language"] = "en"
    st.text(tr("title"))


def test_translators_preserve_required_optional_fallback_and_active_language():
    app = AppTest.from_function(_show_translations).run()
    assert not app.exception
    assert [element.value for element in app.text] == [
        "视频",
        "unknown",
        "",
        "English help",
        "",
        "Video",
    ]
