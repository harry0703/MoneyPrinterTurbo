"""Task restoration only queues state after explicit confirmation."""

from streamlit.testing.v1 import AppTest

from webui.features.tasks import restore_panel


def _show_confirmation():
    from webui.features.tasks.restore_panel import render_task_restore_confirmation

    render_task_restore_confirmation("synthetic-task", tr=str)


def test_confirmation_queues_payload_and_clears_candidate(monkeypatch):
    payload = {
        "task_id": "synthetic-task",
        "subject": "Example",
        "params": {"video_script": "A synthetic story."},
    }
    monkeypatch.setattr(
        restore_panel, "_load_task_restore_payload", lambda task_id: payload
    )
    app = AppTest.from_function(_show_confirmation)
    app.session_state["task_restore_candidate_id"] = "synthetic-task"
    app.run()
    assert not app.exception
    assert "task_restore_payload" not in app.session_state
    app.button(key="confirm_task_restore").click().run()
    assert not app.exception
    assert app.session_state["task_restore_payload"] == payload
    assert "task_restore_candidate_id" not in app.session_state


def test_invalid_payload_cannot_be_confirmed(monkeypatch):
    monkeypatch.setattr(
        restore_panel, "_load_task_restore_payload", lambda task_id: None
    )
    app = AppTest.from_function(_show_confirmation)
    app.session_state["task_restore_candidate_id"] = "synthetic-task"
    app.run()
    assert not app.exception
    assert [item.value for item in app.error] == ["Task Restore Failed"]
    assert app.button[0].key == "cancel_invalid_task_restore"
    app.button(key="cancel_invalid_task_restore").click().run()
    assert not app.exception
    assert "task_restore_payload" not in app.session_state
    assert "task_restore_candidate_id" not in app.session_state
