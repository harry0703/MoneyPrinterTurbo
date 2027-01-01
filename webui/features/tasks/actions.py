"""Task output actions shared by desktop and headless WebUI sessions."""

import os
import shutil
import subprocess
import sys
import webbrowser
from collections.abc import Mapping
from pathlib import Path

import streamlit as st
from loguru import logger

from app.models import const
from app.services import state as sm, task as tm
from app.utils import utils
from webui.features.tasks.history import _active_generation_tasks, task_directory, task_output_path


def _is_headless_server():
    # Docker 或无桌面的服务器部署中，WebUI 进程接触不到用户的桌面环境：
    # xdg-open / webbrowser 只会在容器内静默失败。此时应改为浏览器内预览
    # 视频、以路径提示代替打开目录。macOS/Windows 桌面部署不受影响。
    if sys.platform == "darwin" or sys.platform.startswith("win"):
        return False
    return not (os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY"))


def read_task_video(task_id, video_file):
    """Recheck the deferred download after a file may have moved."""
    path = task_output_path(task_id, video_file)
    if not path or not os.path.isfile(path):
        raise FileNotFoundError("task video is unavailable")
    return Path(path).read_bytes()


def _selected_task_directory(task_id, task_path):
    directory = task_directory(task_id)
    try:
        if directory is not None and os.path.normcase(os.path.abspath(task_path)) == os.path.normcase(directory):
            return directory
    except (OSError, TypeError, ValueError):
        pass
    return None


def open_task_path(task_id, task_path, *, tr, open_desktop_folder=None):
    tasks_root = os.path.abspath(utils.task_dir())
    normalized_path = _selected_task_directory(task_id, task_path)
    if normalized_path is None:
        logger.warning("invalid task folder path")
        return
    if not os.path.isdir(normalized_path):
        return
    if open_desktop_folder is not None:
        open_desktop_folder(Path(normalized_path))
        return
    if _is_headless_server():
        # storage 目录通常以卷挂载映射回宿主机，提示相对路径即可定位文件。
        rel_path = os.path.relpath(normalized_path, os.path.dirname(tasks_root))
        st.toast(f"{tr('Open Task Folder')}: ./storage/{rel_path}", icon="📂")
        return
    webbrowser.open(Path(normalized_path).as_uri())


def open_task_video(task_id, video_file):
    normalized_file = task_output_path(task_id, video_file)

    # 视频路径来自任务目录扫描或运行期状态。这里仍然限制只能打开任务目录
    # 内的文件，避免 UI 操作被异常路径扩展成任意本地文件打开能力。
    if normalized_file is None:
        logger.warning("invalid task video path")
        return
    if not os.path.isfile(normalized_file):
        logger.warning(f"task video does not exist: {normalized_file}")
        return

    if _is_headless_server():
        # 无桌面环境时在任务面板内嵌播放器预览，代替调用系统播放器。
        st.session_state["task_preview_task_id"] = task_id
        st.session_state["task_preview_video_file"] = normalized_file
        return

    try:
        if sys.platform == "darwin":
            subprocess.Popen(["open", normalized_file])
        elif sys.platform.startswith("win"):
            os.startfile(normalized_file)  # type: ignore[attr-defined]
        else:
            subprocess.Popen(["xdg-open", normalized_file])
    except Exception as e:
        logger.error(f"failed to open task video: {normalized_file}, {e}")


def _clear_task_video_preview():
    st.session_state.pop("task_preview_task_id", None)
    st.session_state.pop("task_preview_video_file", None)


def render_task_video_preview(*, tr):
    # 无桌面部署下“播放”按钮的浏览器内回退：在任务面板底部渲染播放器。
    preview_file = st.session_state.get("task_preview_video_file")
    if not preview_file:
        return

    task_id = st.session_state.get("task_preview_task_id")
    preview_file = task_output_path(task_id, preview_file)
    if not preview_file or not os.path.isfile(preview_file):
        _clear_task_video_preview()
        return

    st.divider()
    preview_cols = st.columns([5, 1], vertical_alignment="center")
    task_name = task_id
    preview_cols[0].caption(f"{os.path.basename(preview_file)} · {task_name}")
    closed = preview_cols[1].button(
        "✕",
        key="close_task_video_preview",
        use_container_width=True,
        help=tr("Close"),
    )
    if closed:
        _clear_task_video_preview()
        return
    st.video(preview_file)


def delete_task(task_id, task_path, task_state=None):
    if _selected_task_directory(task_id, task_path) is None:
        logger.warning("invalid task folder path for deletion")
        return False

    # 页面展示的状态可能落后于后台任务。删除前同时检查传入状态、当前会话的
    # 活跃任务和最新状态，避免任务刚开始或已产出中间视频时被误删。
    current_task = None
    try:
        current_task = sm.state.get_task(task_id)
    except Exception as e:
        logger.exception(f"failed to verify task state before deletion: {task_id}, {e}")
        return False

    if current_task is not None and not isinstance(current_task, Mapping):
        logger.warning("refused to delete with malformed task state")
        return False
    task_snapshot = dict(current_task or {})
    if task_snapshot.get("task_id", task_id) != task_id:
        logger.warning("refused to delete mismatched task state")
        return False
    task_snapshot.setdefault("state", task_state)
    if task_id in _active_generation_tasks():
        task_snapshot["state"] = const.TASK_STATE_PROCESSING

    if tm.is_task_busy(task_snapshot):
        logger.warning(f"refused to delete running task: {task_id}")
        return False

    # A queue worker that was declared gone may only be paused; it still holds
    # the task directory and writes it again when it resumes.
    if tm.is_task_directory_held(task_id):
        logger.warning(f"refused to delete task held by a worker process: {task_id}")
        return False

    normalized_path = _selected_task_directory(task_id, task_path)

    # Recheck ownership after reading state and the worker reservation.
    if normalized_path is None:
        logger.warning("invalid task folder path for deletion")
        return False

    try:
        if os.path.lexists(normalized_path):
            if not os.path.isdir(normalized_path):
                return False
            shutil.rmtree(normalized_path)
        # Keep the persisted task available for retry when file removal fails
        # (for example, a video is still locked by another process on Windows).
        if hasattr(sm.state, "delete_task"):
            sm.state.delete_task(task_id)
        logger.info(f"deleted task: {task_id}")
        return True
    except Exception as e:
        logger.exception(f"failed to delete task: {task_id}, {e}")
        return False
