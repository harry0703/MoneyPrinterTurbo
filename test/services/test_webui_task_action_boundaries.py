import os
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from app.models import const
from webui.features.tasks import actions, restore_panel


@pytest.fixture
def output(tmp_path, monkeypatch):
    root = tmp_path / "tasks"
    inside = root / "task" / "final-1.mp4"
    inside.parent.mkdir(parents=True)
    inside.write_bytes(b"known video")
    ui = Mock(session_state={})
    monkeypatch.setattr(actions, "st", ui)
    monkeypatch.setattr(actions.utils, "task_dir", lambda: str(root))
    return root, inside, ui


def test_deferred_download_and_headless_output_are_limited_to_task_root(output, tmp_path, monkeypatch):
    root, inside, ui = output
    other = tmp_path / "outside"
    other.mkdir()
    outside_video = other / "unrelated.mp4"
    outside_video.write_bytes(b"not a task result")
    alias = root / "alias"
    if os.name == "nt":
        # Model a junction without requiring Windows developer-mode privileges.
        alias.mkdir()
        (alias / outside_video.name).write_bytes(b"directory placeholder")
        original = os.path.realpath

        def redirected(path, *args, **kwargs):
            path = os.fspath(path)
            if path == str(alias):
                return str(other)
            if path == str(alias / outside_video.name):
                return str(outside_video)
            return original(path, *args, **kwargs)

        monkeypatch.setattr(os.path, "realpath", redirected)
    else:
        alias.symlink_to(other, target_is_directory=True)
    monkeypatch.setattr(actions, "_is_headless_server", lambda: True)
    open_desktop_folder = Mock()

    assert actions.read_task_video("task", inside) == b"known video"
    for invalid in (outside_video, alias / outside_video.name, root):
        with pytest.raises(FileNotFoundError, match="task video is unavailable"):
            actions.read_task_video("task", invalid)
        actions.open_task_video("task", invalid)
    actions.open_task_path("alias", alias, tr=lambda key: key, open_desktop_folder=open_desktop_folder)
    open_desktop_folder.assert_not_called()
    assert "task_preview_video_file" not in ui.session_state

    ui.session_state["task_preview_task_id"] = "alias"
    ui.session_state["task_preview_video_file"] = str(alias / outside_video.name)
    actions.render_task_video_preview(tr=lambda key: key)
    assert "task_preview_video_file" not in ui.session_state
    ui.video.assert_not_called()

    delete_state = Mock()
    get_state = Mock(return_value={"state": const.TASK_STATE_COMPLETE})
    monkeypatch.setattr(actions.sm, "state", SimpleNamespace(get_task=get_state, delete_task=delete_state))
    monkeypatch.setattr(actions, "_active_generation_tasks", lambda: {})
    monkeypatch.setattr(actions.tm, "is_task_directory_held", lambda _: False)
    assert not actions.delete_task("alias", str(alias), const.TASK_STATE_COMPLETE)
    delete_state.assert_not_called()
    assert outside_video.read_bytes() == b"not a task result"


@pytest.mark.parametrize("operation", ["desktop", "headless", "missing", "failed"])
def test_open_video_routes_without_unhandled_system_errors(output, monkeypatch, operation):
    _, inside, ui = output
    launcher = Mock(side_effect=OSError("desktop launcher is unavailable") if operation == "failed" else None)
    monkeypatch.setattr(actions, "_is_headless_server", lambda: operation == "headless")
    monkeypatch.setattr(actions.sys, "platform", "linux")
    monkeypatch.setattr(actions.subprocess, "Popen", launcher)
    if operation == "missing":
        inside.unlink()
    actions.open_task_video("task", inside)
    if operation in {"desktop", "failed"}:
        launcher.assert_called_once_with(["xdg-open", str(inside)])
    else:
        launcher.assert_not_called()
    assert ui.session_state.get("task_preview_video_file") == (
        str(inside) if operation == "headless" else None
    )


@pytest.mark.parametrize("outcome", ["missing", "cancelled", "confirmed"])
def test_restore_dialog_only_queues_confirmed_payload(monkeypatch, outcome):
    payload = {"subject": "Historic", "params": {"video_subject": "Historic"}}
    state = {"task_restore_candidate_id": "task-1", "video_subject": "Current"}
    ui = Mock(session_state=state)
    ui.button.return_value = outcome == "missing"
    ui.columns.return_value = (
        SimpleNamespace(button=Mock(return_value=outcome == "cancelled")),
        SimpleNamespace(button=Mock(return_value=outcome == "confirmed")),
    )
    monkeypatch.setattr(restore_panel, "st", ui)
    monkeypatch.setattr(
        restore_panel, "_load_task_restore_payload",
        Mock(return_value=None if outcome == "missing" else payload),
    )

    restore_panel.render_task_restore_confirmation("task-1", tr=lambda key: key)

    assert state["video_subject"] == "Current"
    assert "task_restore_candidate_id" not in state
    assert state.get("task_restore_payload") == (payload if outcome == "confirmed" else None)
    ui.rerun.assert_called_once_with(scope="app")
    if outcome == "missing":
        ui.error.assert_called_once_with("Task Restore Failed")


def test_history_metadata_keeps_links_inside_the_selected_task(output, tmp_path, monkeypatch):
    from webui.features.tasks import history, restore

    root, inside, _ = output
    task = inside.parent
    fake_metadata = tmp_path / "other.json"
    fake_metadata.write_text('{"params":{"video_subject":"not this task"}}', encoding="utf-8")
    manifest = task / "script.json"
    if os.name == "nt":
        manifest.write_text("{}", encoding="utf-8")
        original = os.path.realpath
        monkeypatch.setattr(
            os.path, "realpath",
            lambda path, *a, **kw: str(fake_metadata) if os.fspath(path) == str(manifest) else original(path, *a, **kw),
        )
    else:
        manifest.symlink_to(fake_metadata)
    assert history._safe_load_task_script(task.name) == {}
    assert restore._load_task_restore_payload(task.name) is None
    assert restore._load_task_restore_payload(root) is None


def test_restore_selection_and_dismissal_do_not_apply_configuration(monkeypatch):
    state = {"task_delete_candidate": {"task_id": "old"}, "video_subject": "Current"}
    ui = Mock(session_state=state)
    monkeypatch.setattr(restore_panel, "st", ui)
    restore_panel.queue_task_restore("new")
    assert state == {
        "task_restore_candidate_id": "new", "task_manager_popover_nonce": 1,
        "video_subject": "Current",
    }
    ui.rerun.assert_called_once_with(scope="app")
    restore_panel.dismiss_task_restore_dialog()
    assert "task_restore_candidate_id" not in state
    assert "task_restore_payload" not in state


def test_delete_rejects_unknown_worker_state_without_touching_files(output, monkeypatch):
    _, inside, _ = output
    delete = Mock()
    monkeypatch.setattr(
        actions.sm, "state",
        SimpleNamespace(get_task=Mock(side_effect=OSError("state unavailable")), delete_task=delete),
    )
    assert not actions.delete_task("task", str(inside.parent), const.TASK_STATE_COMPLETE)
    delete.assert_not_called()
    assert inside.read_bytes() == b"known video"


@pytest.mark.parametrize("internal_id", [".locks", "..", "CON", "task "])
def test_internal_or_nonportable_task_ids_cannot_authorize_operations(output, internal_id):
    from webui.features.tasks import history

    root, _, _ = output
    assert history.task_directory(internal_id, root=root) is None


def test_actions_reject_other_tasks_but_accept_their_own_results(output, monkeypatch):
    root, own_video, ui = output
    sibling = root / "different-task"
    sibling.mkdir()
    sibling_video = sibling / own_video.name
    sibling_video.write_bytes(b"another video")
    state_delete = Mock()
    get_task = Mock(return_value={"state": const.TASK_STATE_COMPLETE})
    open_folder = Mock()
    monkeypatch.setattr(actions.sm, "state", SimpleNamespace(get_task=get_task, delete_task=state_delete))
    monkeypatch.setattr(actions, "_is_headless_server", lambda: True)

    with pytest.raises(FileNotFoundError, match="task video is unavailable"):
        actions.read_task_video("task", sibling_video)
    actions.open_task_video("task", sibling_video)
    actions.open_task_path("task", sibling, tr=str, open_desktop_folder=open_folder)
    assert not actions.delete_task("task", sibling, const.TASK_STATE_COMPLETE)
    assert not actions.delete_task("task", own_video, const.TASK_STATE_COMPLETE)
    assert "task_preview_video_file" not in ui.session_state
    state_delete.assert_not_called()
    get_task.assert_not_called()
    open_folder.assert_not_called()
    assert sibling_video.read_bytes() == b"another video"

    assert actions.read_task_video(sibling.name, sibling_video) == b"another video"
    actions.open_task_path("task", own_video.parent, tr=str, open_desktop_folder=open_folder)
    open_folder.assert_called_once_with(own_video.parent)


@pytest.mark.parametrize("action", ["history", "completion"])
def test_open_task_folder_escapes_uri_characters(tmp_path, monkeypatch, action):
    from webui.features.generation import run_view

    root = tmp_path / "素材 #1 %20" / "tasks"
    task_id = "12345678-1234-1234-1234-123456789abc"
    folder = root / task_id
    folder.mkdir(parents=True)
    opened = Mock()
    monkeypatch.setattr(actions.utils, "task_dir", lambda: str(root))
    monkeypatch.setattr(actions, "_is_headless_server", lambda: False)
    monkeypatch.setattr("webbrowser.open", opened)

    if action == "history":
        actions.open_task_path(task_id, folder, tr=str)
    else:
        run_view.open_task_folder(task_id)

    opened.assert_called_once_with(folder.as_uri())


def test_history_and_preview_cannot_change_owners(output, monkeypatch):
    from webui.features.tasks import history, restore

    root, own_video, ui = output
    owner = own_video.parent
    sibling = root / "different-task"
    sibling.mkdir()
    sibling_video = sibling / own_video.name
    sibling_video.write_bytes(b"other result")
    own_manifest = owner / "script.json"
    sibling_manifest = sibling / "script.json"
    sibling_manifest.write_text('{"params":{"video_subject":"Other task"}}', encoding="utf-8")
    alias = root / "alias-to-sibling"
    if os.name == "nt":
        alias.mkdir()
        own_manifest.write_text("{}", encoding="utf-8")
        redirects = {str(alias): str(sibling), str(own_manifest): str(sibling_manifest)}
        original = os.path.realpath
        monkeypatch.setattr(
            os.path, "realpath",
            lambda path, *args, **kwargs: redirects.get(os.fspath(path)) or original(path, *args, **kwargs),
        )
    else:
        alias.symlink_to(sibling, target_is_directory=True)
        own_manifest.symlink_to(sibling_manifest)
    assert restore._load_task_restore_payload(alias.name) is None
    assert restore._load_task_restore_payload(owner.name) is None
    assert restore._load_task_restore_payload(sibling.name)["subject"] == "Other task"
    assert alias.name not in {entry["task_id"] for entry in history._scan_history_tasks()}

    monkeypatch.setattr(actions, "_is_headless_server", lambda: True)
    actions.open_task_video(owner.name, own_video)
    assert ui.session_state["task_preview_task_id"] == owner.name
    ui.session_state["task_preview_video_file"] = str(sibling_video)
    actions.render_task_video_preview(tr=str)
    assert "task_preview_video_file" not in ui.session_state
    assert "task_preview_task_id" not in ui.session_state
    ui.video.assert_not_called()


@pytest.mark.parametrize("snapshot", [
    {"task_id": "another-task", "state": const.TASK_STATE_COMPLETE},
    "invalid metadata",
])
def test_delete_does_not_accept_invalid_persisted_task(output, monkeypatch, snapshot):
    _, inside, _ = output
    delete = Mock()
    monkeypatch.setattr(actions.sm, "state", SimpleNamespace(
        get_task=Mock(return_value=snapshot), delete_task=delete,
    ))
    assert not actions.delete_task("task", inside.parent, const.TASK_STATE_COMPLETE)
    delete.assert_not_called()
    assert inside.is_file()
