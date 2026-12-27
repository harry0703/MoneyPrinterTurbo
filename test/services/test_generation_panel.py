import pytest

from app.models import const
from webui.features.generation.progress import (
    elapsed_text, generation_steps, last_successful_check_age, reported_progress,
)


def statuses(task, state=const.TASK_STATE_PROCESSING):
    return [status for _, status in generation_steps(task, state)]


def test_queue_does_not_claim_any_completed_stage():
    assert statuses({"generation_activity": {"phase": "queued"}}) == ["pending"] * 7


def test_current_narration_uses_real_pipeline_milestones():
    assert statuses({"progress": 20, "generation_activity": {"phase": "audio"}}) == [
        "done", "done", "done", "active", "pending", "pending", "pending",
    ]


def test_local_materials_and_disabled_subtitles_are_not_marked_done():
    task = {"progress": 50, "generation_activity": {"phase": "rendering"},
            "generation_skipped_stages": ["terms", "subtitle"]}
    assert statuses(task) == ["done", "done", "skipped", "done", "skipped", "done", "active"]
    assert statuses(dict(task, videos=["video.mp4"]), const.TASK_STATE_COMPLETE) == [
        "done", "done", "skipped", "done", "skipped", "done", "done",
    ]


@pytest.mark.parametrize("phase", ["submitting", "checking", "remote_queued", "generating", "generated", "downloading", "verifying"])
def test_remote_substeps_do_not_create_extra_pipeline_steps(phase):
    task = {"progress": 40, "generation_activity": {"phase": phase, "pipeline_phase": "materials"}}
    assert statuses(task)[4:] == ["done", "active", "pending"]
    # Older remote status records are still readable.
    del task["generation_activity"]["pipeline_phase"]
    assert statuses(task)[4:] == ["done", "active", "pending"]


def test_remote_activity_during_rendering_is_not_material_preparation():
    task = {"progress": 65, "generation_activity": {"phase": "generating", "pipeline_phase": "rendering"}}
    assert statuses(task)[-2:] == ["done", "active"]


@pytest.mark.parametrize("failed_stage,index", [("preflight", 0), ("script", 1), ("audio", 3), ("materials", 5), ("video", 6)])
def test_failure_does_not_mark_future_steps_done(failed_stage, index):
    task = {"progress": 100, "failed_stage": failed_stage, "videos": ["partial.mp4"]}
    assert statuses(task, const.TASK_STATE_FAILED) == ["done"] * index + ["failed"] + ["pending"] * (6-index)


def test_progress_100_does_not_imply_completed_render():
    task = {"progress": 100, "generation_activity": {"phase": "rendering"}}
    assert statuses(task)[-1] == "active"


def test_elapsed_time_freezes_on_terminal_state_and_does_not_guess_historical_finish():
    task = {"generation_submitted_at": 100, "generation_started_at": 110}
    assert elapsed_text(task, const.TASK_STATE_PROCESSING, 165) == "01:05"
    assert elapsed_text(task, const.TASK_STATE_COMPLETE, 1000) is None
    task["generation_finished_at"] = 160
    assert elapsed_text(task, const.TASK_STATE_COMPLETE, 1000) == "01:00"
    assert elapsed_text(task, const.TASK_STATE_FAILED, 2000) == "01:00"


def test_last_check_age_uses_success_timestamp_only():
    activity = {"updated_at": 102}
    assert last_successful_check_age(activity, 102) is None
    activity.update(confirmed_at=103)
    assert last_successful_check_age(activity, 103) == 0
    activity.update(retrying=True, updated_at=112)
    assert last_successful_check_age(activity, 113.9) == 10
    activity.update(retrying=False, confirmed_at=114)
    assert last_successful_check_age(activity, 114.1) == 0
    assert last_successful_check_age(activity, 113) == 0


@pytest.mark.parametrize("value", [None, "", {}, -1, float("nan"), float("inf")])
def test_invalid_success_timestamp_does_not_show_a_check_age(value):
    assert last_successful_check_age({"confirmed_at": value, "updated_at": 100}, 101) is None


def test_remote_id_and_translation_are_escaped(monkeypatch):
    from unittest.mock import Mock
    from webui.features.generation import panel

    render = Mock()
    monkeypatch.setattr(panel.st, "html", render)
    panel._render_remote_id(
        'remote <tag> & "id"',
        tr=lambda key: 'ID <label>: {task_id}' if key == "Generation Remote Task" else 'Copy "ID"',
    )
    content = render.call_args.args[0]
    assert '<code>remote &lt;tag&gt; &amp; &quot;id&quot;</code>' in content
    assert 'ID &lt;label&gt;:' in content
    assert 'aria-label="Copy &quot;ID&quot;"' in content


@pytest.mark.parametrize("value", [None, "bad", float("nan"), float("inf"), []])
def test_malformed_legacy_progress_does_not_break_panel(value):
    assert reported_progress({"progress": value}) == 0
    assert elapsed_text({"generation_submitted_at": value}, const.TASK_STATE_PROCESSING, 100) is None


def test_stage_boundary_does_not_prematurely_mark_materials_complete():
    task = {"progress": 50, "generation_activity": {
        "phase": "verifying", "pipeline_phase": "materials",
    }}
    assert statuses(task)[-2:] == ["active", "pending"]


def test_unexpected_pipeline_failure_uses_reported_parent_stage():
    task = {"progress": 40, "failed_stage": "pipeline", "generation_activity": {
        "phase": "checking", "pipeline_phase": "materials",
    }}
    assert statuses(task, const.TASK_STATE_FAILED)[-2:] == ["failed", "pending"]


def test_log_panel_does_not_read_when_closed_and_preserves_full_records_when_open(monkeypatch):
    from types import SimpleNamespace
    from unittest.mock import Mock
    from webui.features.generation import panel

    class Expander:
        open = False

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

    expander = Expander()
    st = SimpleNamespace(expander=Mock(return_value=expander), code=Mock(), caption=Mock())
    logs = Mock(return_value=["first", "second"])
    ui = {}
    monkeypatch.setattr(panel, "st", st)
    monkeypatch.setattr(panel, "config", SimpleNamespace(ui=ui))
    monkeypatch.setattr(panel, "webui_task", SimpleNamespace(get_task_logs=logs))

    panel._render_generation_logs("job", tr=str)
    logs.assert_not_called()
    assert st.expander.call_args.kwargs["key"] == "generation_logs_job"
    expander.open = True
    panel._render_generation_logs("job", tr=str)
    logs.assert_called_once_with("job")
    st.code.assert_called_once_with("first\nsecond", language=None, height=280, wrap_lines=True)

    logs.return_value = []
    panel._render_generation_logs("job", tr=str)
    st.caption.assert_called_once_with("Generation Logs Empty")

    ui["hide_log"] = True
    st.expander.reset_mock()
    logs.reset_mock()
    panel._render_generation_logs("job", tr=str)
    st.expander.assert_not_called()
    logs.assert_not_called()
