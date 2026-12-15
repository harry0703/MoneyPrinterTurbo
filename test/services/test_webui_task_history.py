import json
from types import SimpleNamespace

import pytest

from webui.features.tasks import history, restore
from webui.features.tasks.history import (
    _build_video_download_name as build_video_download_name,
    _find_final_task_video as find_final_task_video,
    _WINDOWS_RESERVED_FILENAMES as windows_reserved_filenames,
)
from webui.features.tasks.restore import (
    _build_restore_upload_requirements as build_restore_upload_requirements,
    _get_unmet_restore_upload_requirements as get_unmet_restore_upload_requirements,
)


def test_find_final_task_video_ignores_intermediate_files(tmp_path):
    """任务历史只能把 final 成片识别为完成，不能使用合成中间文件。"""
    for file_name in (
        "combined-1.mp4",
        "temp-clip-1.mp4",
        "final-1TEMP_MPY_wvf_snd.mp4",
    ):
        (tmp_path / file_name).touch()

    assert find_final_task_video(tmp_path.name, root=tmp_path.parent) == ""


def test_find_final_task_video_returns_first_numbered_output(tmp_path):
    """多成片任务与运行时结果保持一致，默认播放序号最小的最终视频。"""
    (tmp_path / "final-10.mp4").touch()
    (tmp_path / "final-2.mp4").touch()
    (tmp_path / "final-1.mp4").touch()

    assert find_final_task_video(tmp_path.name, root=tmp_path.parent) == str(tmp_path / "final-1.mp4")


def test_build_video_download_name_uses_subject_and_output_index():
    assert (
        build_video_download_name("A day: in / Shanghai?", 2, 3)
        == "A day in Shanghai-2.mp4"
    )


def test_build_video_download_name_handles_empty_and_long_subjects():
    assert build_video_download_name("  ...  ", 1, 1) == "video.mp4"
    assert len(build_video_download_name("a" * 100, 1, 1)) == 84


def test_build_video_download_name_avoids_windows_reserved_names():
    # 使用官方规则的显式清单，避免测试复制生产代码的 range/comprehension；
    # 如果实现误写范围，集合相等断言会立即失败，而不是与实现一起漏测。
    reserved_names = {
        "CON",
        "PRN",
        "AUX",
        "NUL",
        "COM1",
        "COM2",
        "COM3",
        "COM4",
        "COM5",
        "COM6",
        "COM7",
        "COM8",
        "COM9",
        "COM¹",
        "COM²",
        "COM³",
        "LPT1",
        "LPT2",
        "LPT3",
        "LPT4",
        "LPT5",
        "LPT6",
        "LPT7",
        "LPT8",
        "LPT9",
        "LPT¹",
        "LPT²",
        "LPT³",
    }
    assert windows_reserved_filenames == reserved_names

    for reserved_name in reserved_names:
        assert (
            build_video_download_name(reserved_name.lower(), 1, 1)
            == f"_{reserved_name.lower()}.mp4"
        )
        assert (
            build_video_download_name(f"{reserved_name}.topic", 2, 3)
            == f"_{reserved_name}.topic-2.mp4"
        )

    assert build_video_download_name("con .topic", 1, 1) == "_con .topic.mp4"


def test_build_video_download_name_does_not_overmatch_similar_names():
    """只处理 Windows 真实保留名，不能误伤相邻但合法的普通主题。"""

    for safe_name in ("COM0", "COM10", "LPT0", "LPT10", "COM⁴", "LPT⁴"):
        assert build_video_download_name(safe_name, 1, 1) == f"{safe_name}.mp4"


def test_restore_requirements_block_missing_uploaded_files():
    params = {
        "video_source": "local",
        "custom_audio_file": "/old-task/custom-audio.wav",
        "voice_name": "zh-CN-XiaoxiaoNeural-Female",
    }
    requirements = build_restore_upload_requirements(params)

    assert get_unmet_restore_upload_requirements(
        requirements,
        video_source="local",
        voice_name=params["voice_name"],
        has_local_materials=False,
        has_custom_audio=False,
    ) == {"local_materials", "custom_audio"}


def test_restore_requirements_allow_explicit_replacements():
    requirements = build_restore_upload_requirements(
        {
            "video_source": "local",
            "custom_audio_file": "/old-task/custom-audio.wav",
            "voice_name": "zh-CN-XiaoxiaoNeural-Female",
        }
    )

    assert not get_unmet_restore_upload_requirements(
        requirements,
        video_source="pexels",
        voice_name="en-US-JennyNeural-Female",
        has_local_materials=False,
        has_custom_audio=False,
    )


def test_restore_requirements_require_file_in_upload_voice_mode():
    """恢复上传配音任务时，继续使用上传模式必须重新选择音频文件。"""
    requirements = build_restore_upload_requirements(
        {
            "video_source": "pexels",
            "custom_audio_file": "/old-task/custom-audio.wav",
            "voice_name": "zh-CN-XiaoxiaoNeural-Female",
        }
    )

    assert get_unmet_restore_upload_requirements(
        requirements,
        video_source="pexels",
        voice_name="zh-CN-XiaoxiaoNeural-Female",
        has_local_materials=False,
        has_custom_audio=False,
        voice_mode="upload",
    ) == {"custom_audio"}


def test_restore_requirements_allow_replacing_upload_with_other_voice_modes():
    """用户主动切换到自动配音或无配音时，不再强制恢复历史上传文件。"""
    requirements = build_restore_upload_requirements(
        {
            "video_source": "pexels",
            "custom_audio_file": "/old-task/custom-audio.wav",
            "voice_name": "zh-CN-XiaoxiaoNeural-Female",
        }
    )

    for voice_mode in ("tts", "none"):
        assert not get_unmet_restore_upload_requirements(
            requirements,
            video_source="pexels",
            voice_name="zh-CN-XiaoxiaoNeural-Female",
            has_local_materials=False,
            has_custom_audio=False,
            voice_mode=voice_mode,
        )


@pytest.mark.parametrize("payload", [[], {"params": []}, {"script": []}])
def test_history_scan_skips_non_object_script_payload(tmp_path, payload, monkeypatch):
    """One malformed historical artifact must not break the task panel."""
    tasks_root = tmp_path / "tasks"
    task_dir = tasks_root / "broken-task"
    task_dir.mkdir(parents=True)
    (task_dir / "script.json").write_text(json.dumps(payload), encoding="utf-8")

    monkeypatch.setattr(history, "utils", SimpleNamespace(task_dir=lambda: str(tasks_root)))
    tasks = history._scan_history_tasks()

    assert len(tasks) == 1
    assert tasks[0]["task_id"] == "broken-task"
    assert tasks[0]["subject"] == "broken-task"


def test_find_final_task_video_ignores_directories_and_broken_links(tmp_path):
    (tmp_path / "final-1.mp4").mkdir()
    (tmp_path / "final-2.mp4").symlink_to(tmp_path / "missing.mp4")
    assert find_final_task_video(tmp_path.name, root=tmp_path.parent) == ""
    (tmp_path / "final-3.mp4").touch()
    assert find_final_task_video(tmp_path.name, root=tmp_path.parent) == str(tmp_path / "final-3.mp4")


def test_load_restore_payload_uses_saved_script_and_terms(tmp_path, monkeypatch):
    root = tmp_path / "tasks"
    task = root / "task-1"
    task.mkdir(parents=True)
    (task / "script.json").write_text(
        json.dumps({
            "params": {
                "video_subject": "Saved subject",
                "video_script": "old",
                "video_terms": "old",
                "video_source": "local",
                "custom_audio_file": "/previous/audio.wav",
            },
            "script": "Generated script",
            "search_terms": ["mountains", "river"],
        }),
        encoding="utf-8",
    )
    monkeypatch.setattr(restore, "utils", SimpleNamespace(task_dir=lambda: str(root)))
    payload = restore._load_task_restore_payload("task-1")
    assert payload["task_id"] == "task-1"
    assert payload["subject"] == "Saved subject"
    assert payload["params"]["video_script"] == "Generated script"
    assert payload["params"]["video_terms"] == ["mountains", "river"]
    assert build_restore_upload_requirements(payload["params"])["local_materials"]
    assert build_restore_upload_requirements(payload["params"])["custom_audio"]


def test_load_restore_payload_rejects_paths_outside_task_root(tmp_path, monkeypatch):
    root = tmp_path / "tasks"
    root.mkdir()
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "script.json").write_text(
        json.dumps({"params": {"video_subject": "not a task"}}), encoding="utf-8"
    )
    monkeypatch.setattr(restore, "utils", SimpleNamespace(task_dir=lambda: str(root)))
    assert restore._load_task_restore_payload("../outside") is None
    assert restore._load_task_restore_payload(str(outside)) is None
    assert restore._load_task_restore_payload("missing") is None
    try:
        (root / "linked-task").symlink_to(outside, target_is_directory=True)
    except OSError:
        return
    assert restore._load_task_restore_payload("linked-task") is None


@pytest.mark.parametrize("params", [[], {"video_subject": "Invalid", "video_count": 0}])
def test_load_restore_payload_rejects_invalid_params(tmp_path, monkeypatch, params):
    task = tmp_path / "task-1"
    task.mkdir()
    (task / "script.json").write_text(
        json.dumps({"params": params}), encoding="utf-8"
    )
    monkeypatch.setattr(restore, "utils", SimpleNamespace(task_dir=lambda: str(tmp_path)))
    assert restore._load_task_restore_payload("task-1") is None
