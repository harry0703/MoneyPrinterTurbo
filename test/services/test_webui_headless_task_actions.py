import os
import sys
from pathlib import Path
from unittest.mock import patch

import pytest
from streamlit.testing.v1 import AppTest

from app.config import config

# webui/Main.py 在导入 app.services.material 时会连带导入 moviepy，而 moviepy 在
# 导入期就要解析 FFmpeg 可执行文件（依赖 sys.platform 选择平台二进制），numpy 也
# 会按 sys.platform 决定是否调用 os.uname()。这些解析必须先于下面的 fixture 完成，
# 否则在 Windows 上模拟无桌面服务器时会去找 Linux 版 FFmpeg 或直接抛 AttributeError。
from app.services import material as _material  # noqa: F401
from app.services import state as sm
from app.utils import utils

ROOT_DIR = Path(__file__).parent.parent.parent
WEBUI_MAIN = ROOT_DIR / "webui" / "Main.py"


@pytest.fixture
def headless_task_app(tmp_path, monkeypatch):
    # 使用独立任务目录避免读取或修改开发者的真实生成记录。测试文件只需要被
    # Streamlit 注册为媒体资源，不参与视频解码，因此无需在单元测试中调用
    # FFmpeg 生成素材，能够稳定覆盖无桌面服务器的 UI 分支。
    tasks_dir = tmp_path / "storage" / "tasks"
    task_dir = tasks_dir / "headless-test"
    task_dir.mkdir(parents=True)
    video_file = task_dir / "final-1.mp4"
    video_file.write_bytes(b"test video payload")

    monkeypatch.setattr(utils, "task_dir", lambda: str(tasks_dir))
    monkeypatch.setattr(sm.state, "get_all_tasks", lambda *_args, **_kwargs: ([], 0))
    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.delenv("DISPLAY", raising=False)
    monkeypatch.delenv("WAYLAND_DISPLAY", raising=False)

    # AppTest 会多次重新执行页面脚本；配置保存必须在整个测试生命周期内保持
    # 隔离，防止控件初始化意外写入开发者的 config.toml。
    with patch.object(config, "try_save_config", return_value=True):
        app = AppTest.from_file(str(WEBUI_MAIN), default_timeout=60)
        # The task list is intentionally not rendered while the popover is closed.
        app.session_state["task_manager_popover_0"] = True
        app.run()
        yield app, video_file


def _button_by_key_prefix(app, key_prefix):
    return next(button for button in app.button if str(button.key).startswith(key_prefix))


def test_headless_play_renders_and_closes_browser_preview(headless_task_app):
    app, video_file = headless_task_app

    _button_by_key_prefix(app, "play_task_all_headless-test").click()
    app.run()

    assert not app.exception
    assert app.session_state["task_preview_video_file"] == str(video_file.resolve())
    assert app.session_state["task_preview_task_id"] == "headless-test"
    assert len(app.get("video")) == 1

    _button_by_key_prefix(app, "close_task_video_preview").click()
    app.run()

    assert "task_preview_video_file" not in app.session_state
    assert "task_preview_task_id" not in app.session_state
    assert len(app.get("video")) == 0


def test_headless_open_folder_shows_host_mapped_path(headless_task_app):
    app, _ = headless_task_app

    _button_by_key_prefix(app, "open_task_all_headless-test").click()
    app.run()

    assert not app.exception
    # _open_task_path() 用 os.path.relpath() 生成相对部分，因此分隔符跟随运行
    # 测试的平台。headless 分支是靠 monkeypatch sys.platform 进入的，在 Windows
    # 上提示文本仍会带反斜杠，断言不能写死 POSIX 分隔符。
    expected_folder = os.path.join("tasks", "headless-test")
    assert any(
        f"./storage/{expected_folder}" in toast.value for toast in app.get("toast")
    )



def test_task_delete_requires_confirmation_and_cancel_keeps_files(headless_task_app):
    app, video_file = headless_task_app

    _button_by_key_prefix(app, "delete_task_all_headless-test").click()
    app.run()
    assert not app.exception
    assert video_file.exists()
    assert app.session_state["task_delete_candidate"]["task_id"] == "headless-test"

    _button_by_key_prefix(app, "cancel_task_delete").click()
    app.run()
    assert not app.exception
    assert video_file.exists()
    assert "task_delete_candidate" not in app.session_state
    assert not any(button.key == "confirm_task_delete" for button in app.button)


def test_confirm_task_delete_removes_files(headless_task_app, monkeypatch):
    from app.services import task as tm

    app, video_file = headless_task_app
    monkeypatch.setattr(tm, "is_task_directory_held", lambda _task_id: False)
    monkeypatch.setattr(sm.state, "get_task", lambda _task_id: None)
    monkeypatch.setattr(sm.state, "delete_task", lambda _task_id: None)
    _button_by_key_prefix(app, "delete_task_all_headless-test").click()
    app.run()
    assert video_file.exists()
    _button_by_key_prefix(app, "confirm_task_delete").click()
    app.run()
    assert not app.exception
    assert not video_file.parent.exists()
    assert "task_delete_candidate" not in app.session_state


def test_closed_task_popover_does_not_render_history(headless_task_app):
    app, _ = headless_task_app
    app.session_state["task_manager_popover_0"] = False
    app.run()
    assert not app.exception
    assert not any(str(button.key).startswith("play_task_") for button in app.button)
    assert "task_manager_history_snapshot" not in app.session_state
    app.session_state["task_manager_popover_0"] = True
    app.run()
    assert not app.exception
    _button_by_key_prefix(app, "play_task_all_headless-test")
