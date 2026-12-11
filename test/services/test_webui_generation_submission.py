from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from app.models.schema import VideoParams
from app.services import loomloom
from webui.features.generation import admission, run_view, submission


class StopRendering(Exception):
    pass


def _submit(params, *, has_local_materials=True):
    submission.submit_generation_from_webui(
        params, [], None, None, "none", has_local_materials=has_local_materials,
        unmet_restore_requirements=(), tr=lambda key: key,
    )


@pytest.fixture
def handoff(monkeypatch):
    ui = Mock(session_state={"pending_generation_task_id": "new-task"}, query_params={})
    ui.stop.side_effect = StopRendering
    monkeypatch.setattr(submission, "st", ui)
    monkeypatch.setattr(submission, "_save_runtime_config", Mock())
    monkeypatch.setattr(submission, "_add_active_generation_task", Mock())
    monkeypatch.setattr(submission, "_remove_active_generation_task", Mock())
    monkeypatch.setattr(submission, "stage_generation_uploads", Mock(return_value=None))
    monkeypatch.setattr(submission.webui_task, "submit_generation", Mock(return_value="existing-task"))
    monkeypatch.setattr(submission.webui_task, "is_generation_active", Mock(side_effect=lambda task_id: task_id == "existing-task"))
    return ui


def test_admission_failure_never_stages_or_submits(handoff):
    params = VideoParams(video_subject="A test", video_source="local")
    with pytest.raises(StopRendering):
        _submit(params, has_local_materials=False)
    submission.stage_generation_uploads.assert_not_called()
    submission.webui_task.submit_generation.assert_not_called()
    submission._remove_active_generation_task.assert_called_once_with("new-task")
    handoff.error.assert_called_once_with("Please Upload Local Materials First")


def test_redirects_to_worker_deduplicated_task_id(handoff):
    params = VideoParams(video_subject="A test", video_source="local")
    _submit(params)
    assert handoff.session_state["current_generation_task_id"] == "existing-task"
    assert handoff.query_params["generation_task"] == "existing-task"
    assert submission._add_active_generation_task.call_args.args == ("existing-task",)
    submission._remove_active_generation_task.assert_called_once_with("new-task")
    submission._save_runtime_config.assert_called_once()
    submission.webui_task.submit_generation.assert_called_once()
    handoff.rerun.assert_called_once()


@pytest.mark.parametrize("accepted", [False, True])
def test_paid_quote_cleared_only_after_worker_accepts(handoff, monkeypatch, accepted):
    params = VideoParams(video_subject="A test", video_source="loomloom")
    handoff.session_state.update(
        loomloom_video_batch="old batch", loomloom_video_quote="old quote",
        loomloom_video_input_signature="signature", loomloom_video_client_request_id="request-id",
    )
    paid_request = object()
    monkeypatch.setattr(submission, "prepare_generation_inputs", lambda *_, **__: {
        "loomloom_video_request": paid_request,
    })
    if accepted:
        _submit(params)
        assert handoff.session_state["loomloom_video_batch"] is None
        assert handoff.session_state["loomloom_video_quote"] is None
        assert handoff.session_state["loomloom_video_client_request_id"] == ""
    else:
        submission.webui_task.submit_generation.side_effect = RuntimeError("queue unavailable")
        with pytest.raises(StopRendering):
            _submit(params)
        assert handoff.session_state["loomloom_video_quote"] == "old quote"
        assert handoff.session_state["loomloom_video_client_request_id"] == "request-id"
        handoff.rerun.assert_not_called()
    assert submission.webui_task.submit_generation.call_args.kwargs["loomloom_video_request"] is paid_request


def test_missing_paid_request_identity_is_rejected_as_invalid_admission(monkeypatch):
    params = VideoParams(video_subject="A test", video_source="loomloom")
    batch = loomloom.LoomLoomVideoBatch(({"modelChoice": "test-model"},))
    settings = loomloom.LoomLoomSettings("https://example.test", "synthetic-key", "listing")
    monkeypatch.setattr(admission, "st", SimpleNamespace(session_state={
        "loomloom_video_batch": batch, "loomloom_video_quote": SimpleNamespace(listing_version_id="version"),
        "loomloom_video_input_signature": "signature", "loomloom_video_confirm_charge": True,
    }))
    monkeypatch.setattr(admission, "current_loomloom_video_quote_context", lambda _: (batch, "signature"))
    monkeypatch.setattr(admission, "create_loomloom_video_backend", lambda: SimpleNamespace(settings=settings))
    with pytest.raises(admission.GenerationAdmissionError, match="video client request id"):
        admission.prepare_generation_inputs(
            params, "none", has_local_materials=True, has_custom_audio=False,
            unmet_restore_requirements=(), tr=lambda key: key,
        )


def test_unavailable_status_never_enables_duplicate_submit(monkeypatch):
    get_task = Mock(side_effect=OSError("state store offline"))
    monkeypatch.setattr(run_view.sm, "state", SimpleNamespace(get_task=get_task))
    monkeypatch.setattr(run_view.webui_task, "is_generation_active", lambda _: False)
    assert run_view.generation_is_busy("known-task")
    assert not run_view.generation_is_busy("")
    get_task.assert_called_once_with("known-task")


def test_staging_uses_generated_name_and_does_not_create_unsupported_directory(tmp_path):
    from pathlib import Path
    from webui.features.generation.staging import build_uploaded_file_path

    directory = tmp_path / "task"
    path = build_uploaded_file_path(SimpleNamespace(name="Chosen Name.WAV"), directory, {".wav"}, "voice")
    assert Path(path).parent == directory.resolve()
    assert Path(path).name.startswith("voice-")
    assert Path(path).suffix == ".wav"
    assert "Chosen Name" not in path

    unknown = tmp_path / "unused"
    with pytest.raises(ValueError, match="unsupported uploaded file type"):
        build_uploaded_file_path(SimpleNamespace(name="wrong.txt"), unknown, {".wav"}, "voice")
    assert not unknown.exists()


@pytest.mark.parametrize("worker_active", [False, True])
def test_generate_button_reservation_never_creates_second_entry_for_running_job(monkeypatch, worker_active):
    from uuid import UUID
    from webui.features.generation import controls

    ui = Mock(session_state={"video_script": "Draft narration"})
    mark_active = Mock()
    monkeypatch.setattr(controls, "st", ui)
    monkeypatch.setattr(controls, "current_generation_task_id", lambda: "ongoing-job")
    monkeypatch.setattr(controls.webui_task, "is_generation_active", lambda _: worker_active)
    monkeypatch.setattr(controls, "_add_active_generation_task", mark_active)

    controls.prepare_generation_task()
    reservation = ui.session_state["pending_generation_task_id"]
    if worker_active:
        assert reservation == "ongoing-job"
        mark_active.assert_not_called()
    else:
        assert str(UUID(reservation)) == reservation
        mark_active.assert_called_once_with(reservation, subject="Draft narration")


@pytest.mark.parametrize("uploads_ready", [False, True])
def test_restore_upload_warnings_and_resolved_state(monkeypatch, uploads_ready):
    from webui.features.generation import controls

    recovery = {"local_materials": True, "custom_audio": True}
    ui = Mock(session_state={"task_restore_upload_requirements": recovery})
    ui.button.return_value = False
    monkeypatch.setattr(controls, "st", ui)
    monkeypatch.setattr(controls, "current_generation_task_id", lambda: "existing-task")
    monkeypatch.setattr(controls, "generation_is_busy", lambda _: True)
    monkeypatch.setattr(controls, "_render_settings_transfer", Mock())
    monkeypatch.setattr(controls, "render_current_generation_task", Mock())

    assert not controls.render_generation_controls(
        VideoParams(video_subject="Historic", video_source="local"),
        [object()] if uploads_ready else [],
        object() if uploads_ready else None, None, "upload",
        tr=lambda key: key, provider_labels=lambda: {}, render_onboarding_tour=Mock(),
    )
    assert ui.button.call_args.kwargs["disabled"]
    if uploads_ready:
        ui.warning.assert_not_called()
        assert "task_restore_upload_requirements" not in ui.session_state
    else:
        assert {call.args[0] for call in ui.warning.call_args_list} == {
            "Task Restore Local Materials Warning", "Task Restore Custom Audio Warning",
        }
        assert ui.session_state["task_restore_upload_requirements"] == recovery
