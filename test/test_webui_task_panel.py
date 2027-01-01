"""Task history rows must stay distinct for every supported directory name."""

from types import SimpleNamespace

import pytest
from streamlit.testing.v1 import AppTest

from webui.features.tasks import history


def _show_history():
    from webui.features.tasks.history import _scan_history_tasks
    from webui.features.tasks.panel import _render_task_table

    _render_task_table(_scan_history_tasks(), "all", tr=str, is_desktop=False)


@pytest.mark.parametrize(
    "first, second",
    [
        ("Spring 2027", "Spring-2027"),
        (
            "23d36e80-437b-4abd-aa1d-c186c8ec4444 - Copy",
            "23d36e80-437b-4abd-aa1d-c186c8ec4444 - Copy (2)",
        ),
    ],
)
def test_similar_task_names_keep_separate_restore_buttons(tmp_path, monkeypatch, first, second):
    monkeypatch.setattr(history, "utils", SimpleNamespace(task_dir=lambda: str(tmp_path)))
    for name in (first, second):
        folder = tmp_path / name
        folder.mkdir()
        (folder / "script.json").write_text(
            '{"params": {"video_subject": "Trip"}}', encoding="utf-8"
        )

    app = AppTest.from_function(_show_history, default_timeout=30).run()
    assert not app.exception
    for name in (first, second):
        app.button(key=f"restore_task_all_{name}").click().run()
        assert not app.exception
        assert app.session_state["task_restore_candidate_id"] == name
