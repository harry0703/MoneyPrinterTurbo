import importlib.util
import json
from pathlib import Path
from subprocess import CompletedProcess
from unittest.mock import patch

import pytest


spec = importlib.util.spec_from_file_location("mpt_agent_spawn_manifest", Path(__file__).resolve().parents[2] / "docs/skill/mpt_agent.py")
agent = importlib.util.module_from_spec(spec)
spec.loader.exec_module(agent)


def test_actual_process_start_failure_records_terminal_manifest(tmp_path):
    missing_executable = str(tmp_path / "removed-uv")
    with patch.object(agent.shutil, "which", return_value=missing_executable), patch.object(agent, "run_checked"):
        with pytest.raises((OSError, agent.SkillError)):
            agent.generate_video(tmp_path, "fixture subject", [])
    payload = json.loads(agent.result_manifest_path(tmp_path).read_text())
    assert payload["status"] == "failed"
    assert payload["video_files"] == []
    assert payload["task_id"] and payload["log_file"]
    assert "start" in payload["error"]


@pytest.mark.parametrize(
    ("uv", "sync_result"),
    [
        (None, None),
        ("uv", OSError("local diagnostic")),
        ("uv", CompletedProcess(["uv", "sync", "--frozen"], 1, "local diagnostic")),
    ],
    ids=["missing-uv", "sync-spawn-error", "sync-nonzero-exit"],
)
def test_dependency_failure_replaces_previous_success(tmp_path, uv, sync_result):
    manifest = agent.write_result_manifest(
        tmp_path,
        {
            "status": "completed",
            "subject": "old",
            "task_id": "old",
            "video_files": ["old.mp4"],
        },
    )
    with (
        patch.object(agent.shutil, "which", return_value=uv),
        patch.object(agent.subprocess, "run", side_effect=[sync_result]) as run,
        pytest.raises((OSError, agent.SkillError)),
    ):
        agent.generate_video(tmp_path, "new", [])

    assert run.call_count == (0 if uv is None else 1)
    text = manifest.read_text(encoding="utf-8")
    payload = json.loads(text)
    assert payload["status"] == "failed"
    assert payload["subject"] == "new"
    assert payload["video_files"] == []
    assert "uv" in payload["error"]
    assert "task_id" not in payload
    assert "local diagnostic" not in text


def test_manifest_write_error_preserves_sync_failure(tmp_path, capsys):
    with (
        patch.object(agent.shutil, "which", return_value="uv"),
        patch.object(agent, "run_checked", side_effect=agent.SkillError("sync failed")),
        patch.object(
            agent, "write_result_manifest", side_effect=OSError("disk full")
        ) as write,
        pytest.raises(agent.SkillError, match="sync failed"),
    ):
        agent.generate_video(tmp_path, "new", [])
    write.assert_called_once()
    assert "latest-result.json" in capsys.readouterr().err
