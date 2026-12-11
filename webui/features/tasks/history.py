"""Task history, state projection and safe artifact naming."""

import json
import os
import re
from datetime import datetime

import streamlit as st
from loguru import logger

from app.models import const
from app.services import state as sm
from app.utils import utils


_FINAL_VIDEO_PATTERN = re.compile(
    r"^final-(?P<index>\d+)\.(?P<extension>mp4|mov|mkv|webm)$",
    re.IGNORECASE,
)
# 与 app/services/bgm.py、app/services/material_upload.py 的上传文件名规则共用
# 同一份清单：除路径分隔符与 Win32 非法字符外，还要移除所有控制符和会改变显示
# 形态的字符。此前只拦截 ord < 32（C0 控制符），漏掉了同一类问题的另一半：
# * C1 控制符 U+007F-U+009F：会原样进入下载文件名、日志和界面。
# * 双向文本控制符 U+200E/U+200F/U+202A-U+202E/U+2066-U+2069：U+202E 之后的
#   字符会被反向渲染，``holiday<U+202E>4pm`` 看起来像另一个扩展名。
# * U+2028/U+2029（Unicode 行/段分隔符）能在一行日志里制造视觉换行。
# 视频主题是用户自由输入的文本，可以直接粘贴这些字符，因此必须在这里过滤。
# 字符串不使用 r'' 前缀：``\\`` 表示要排除的反斜杠本身，``\x``/``\u`` 转义由
# Python 解析，避免把转义文本写进字符集。
_DOWNLOAD_FILENAME_INVALID_PATTERN = re.compile(
    "[<>:\"/\\\\|?*\\x00-\\x1f\\x7f-\\x9f"
    "\\u200e\\u200f\\u2028\\u2029\\u202a-\\u202e\\u2066-\\u2069]"
)
_WINDOWS_RESERVED_FILENAMES = frozenset(
    {"CON", "PRN", "AUX", "NUL"}
    | {
        f"{prefix}{number}"
        for prefix in ("COM", "LPT")
        for number in range(1, 10)
    }
    # Win32 还会把 Latin-1 上标数字 ¹、²、³ 识别为设备编号。虽然这类主题
    # 很少见，但仍会导致 Windows 下载失败，因此与普通数字保留名统一处理。
    | {
        f"{prefix}{number}"
        for prefix in ("COM", "LPT")
        for number in ("¹", "²", "³")
    }
)


def _format_task_time(timestamp):
    if not timestamp:
        return "-"
    return datetime.fromtimestamp(timestamp).strftime("%Y-%m-%d %H:%M")


def _format_task_subject(subject, max_length=30):
    subject = str(subject or "").replace("\n", " ").strip()
    if len(subject) <= max_length:
        return subject or "-"
    return f"{subject[:max_length]}..."


def _valid_task_id(task_id):
    # Keep legacy directory names, but require one portable path component.
    return (
        isinstance(task_id, str)
        and bool(task_id)
        and not task_id.startswith(".")
        and not task_id.endswith((".", " "))
        and not _DOWNLOAD_FILENAME_INVALID_PATTERN.search(task_id)
        and task_id.split(".", 1)[0].rstrip().upper() not in _WINDOWS_RESERVED_FILENAMES
    )


def task_directory(task_id, *, root=None):
    """Resolve a task's own directory without accepting aliases to other tasks."""
    if not _valid_task_id(task_id):
        return None
    try:
        root = os.path.abspath(utils.task_dir() if root is None else root)
        directory = os.path.join(root, task_id)
        expected = os.path.join(os.path.realpath(root), task_id)
        if os.path.islink(directory):
            return None
        if os.path.normcase(os.path.realpath(directory)) != os.path.normcase(expected):
            return None
        return directory
    except (OSError, TypeError, ValueError):
        return None


def task_output_path(task_id, value, *, root=None):
    """Require both the supplied and resolved artifact to belong to this task."""
    if not value:
        return None
    try:
        root = os.path.abspath(utils.task_dir() if root is None else root)
        directory = task_directory(task_id, root=root)
        if directory is None:
            return None
        path = os.path.abspath(value)
        # Do not re-resolve the task leaf as an authority: it might now be a
        # redirect. The canonical owner is derived from the configured root.
        expected = os.path.join(os.path.realpath(root), task_id)
        for candidate, parent in ((path, directory), (os.path.realpath(path), expected)):
            candidate, parent = map(os.path.normcase, (candidate, parent))
            if candidate == parent or os.path.commonpath((candidate, parent)) != parent:
                return None
        return path
    except (OSError, TypeError, ValueError):
        return None


def _safe_load_task_script(task_id, *, root=None):
    task_path = task_directory(task_id, root=root)
    if task_path is None:
        return {}
    script_file = task_output_path(task_id, os.path.join(task_path, "script.json"), root=root)
    if not script_file or not os.path.isfile(script_file):
        return {}

    try:
        with open(script_file, "r", encoding="utf-8") as f:
            payload = json.load(f)
        if not isinstance(payload, dict):
            logger.warning(f"task script data is not an object: {script_file}")
            return {}
        return payload
    except Exception as e:
        logger.warning(f"failed to read task script data: {script_file}, {e}")
        return {}


def _find_final_task_video(task_id: str, *, root=None) -> str:
    """
    返回任务目录中序号最小的最终成片。

    合成流程还会产生 combined、temp-clip 和 MoviePy 临时文件，这些文件不能
    表示任务已成功完成，因此这里只接受 ``final-<序号>.<扩展名>``。
    """
    task_path = task_directory(task_id, root=root)
    if task_path is None:
        return ""
    try:
        files = os.listdir(task_path)
    except OSError:
        return ""

    candidates = []
    for file_name in files:
        match = _FINAL_VIDEO_PATTERN.fullmatch(file_name)
        if match:
            file_path = task_output_path(task_id, os.path.join(task_path, file_name), root=root)
            if file_path and os.path.isfile(file_path):
                candidates.append((int(match.group("index")), file_path))

    if not candidates:
        return ""

    _, file_path = min(candidates, key=lambda item: item[0])
    return file_path


def _normalize_task_state(state):
    if state in (
        const.TASK_STATE_COMPLETE,
        const.TASK_STATE_FAILED,
        const.TASK_STATE_PROCESSING,
    ):
        return state
    try:
        return int(state)
    except (TypeError, ValueError):
        return state


def _active_generation_tasks():
    tasks = st.session_state.setdefault("active_generation_tasks", {})
    if not isinstance(tasks, dict):
        tasks = {}
        st.session_state["active_generation_tasks"] = tasks
    return tasks


def _add_active_generation_task(task_id, subject=None):
    tasks = _active_generation_tasks()
    task = tasks.setdefault(task_id, {})
    task["subject"] = subject or task.get("subject") or task_id
    task["mtime"] = task.get("mtime") or datetime.now().timestamp()


def _remove_active_generation_task(task_id):
    tasks = _active_generation_tasks()
    if task_id in tasks:
        del tasks[task_id]
    if st.session_state.get("pending_generation_task_id") == task_id:
        del st.session_state["pending_generation_task_id"]


def _task_state_filter_key(task):
    normalized_state = _normalize_task_state(task.get("state"))
    if normalized_state == const.TASK_STATE_PROCESSING:
        return "processing"
    if normalized_state == const.TASK_STATE_FAILED:
        return "failed"
    if normalized_state == const.TASK_STATE_COMPLETE or task["video_file"]:
        return "complete"
    return "history"


def _scan_history_tasks(limit=30):
    tasks_root = utils.task_dir()
    if not os.path.isdir(tasks_root):
        return []

    # Read directory metadata before opening individual task manifests. The
    # visible task manager requests an uncapped, short-lived history snapshot.
    task_entries = []
    try:
        with os.scandir(tasks_root) as entries:
            for entry in entries:
                try:
                    if entry.name.startswith(".") or not entry.is_dir(
                        follow_symlinks=False
                    ):
                        continue
                    if task_directory(entry.name, root=tasks_root) is None:
                        continue
                    task_entries.append(
                        (
                            entry.stat(follow_symlinks=False).st_mtime,
                            entry.name,
                            entry.path,
                        )
                    )
                except OSError as e:
                    # 单个任务目录可能正在被删除，不应因此让整个任务面板失效。
                    logger.debug(f"skip unavailable task directory: {entry.path}, {e}")
    except OSError as e:
        logger.warning(f"failed to scan task directory: {tasks_root}, {e}")
        return []

    task_entries.sort(key=lambda item: item[0], reverse=True)
    tasks = []
    for mtime, name, task_path in task_entries[:limit]:
        script_data = _safe_load_task_script(name, root=tasks_root)
        params_data = script_data.get("params", {})
        if not isinstance(params_data, dict):
            params_data = {}
        script_text = script_data.get("script", "")
        if not isinstance(script_text, str):
            script_text = ""
        video_file = _find_final_task_video(name, root=tasks_root)
        subject = (
            params_data.get("video_subject")
            or script_text[:40]
            or name
        )
        tasks.append(
            {
                "task_id": name,
                "subject": subject,
                "state": const.TASK_STATE_COMPLETE if video_file else None,
                "progress": 100 if video_file else 0,
                "mtime": mtime,
                "task_path": task_path,
                "video_file": video_file,
                "source": "history",
            }
        )

    return tasks


def _collect_task_summaries(limit=20, *, include_history=True, history_snapshot=None):
    history_tasks = (
        {task["task_id"]: task for task in (
            history_snapshot if history_snapshot is not None
            else _scan_history_tasks(limit=None if limit is None else 50)
        )}
        if include_history else {}
    )
    active_tasks = _active_generation_tasks()

    runtime_tasks = []
    try:
        runtime_tasks, total = sm.state.get_all_tasks(1, 50)
        if limit is None and total > 50:
            # Fetch remaining IDs once instead of repeatedly scanning Redis for
            # every page. Keep the first page even if a later lookup fails.
            known_ids = {
                task["task_id"] for task in runtime_tasks
                if isinstance(task, dict) and _valid_task_id(task.get("task_id"))
            }
            for task_id in sm.state.list_task_ids():
                if not _valid_task_id(task_id) or task_id in known_ids:
                    continue
                try:
                    task = sm.state.get_task(task_id)
                except Exception as e:
                    logger.warning(f"failed to load task {task_id}: {e}")
                    continue
                if task:
                    runtime_tasks.append(task)
    except Exception as e:
        logger.warning(f"failed to load runtime tasks: {e}")

    # The paginated state view can omit this session's newer tasks after 50
    # older records. Read those active IDs directly so a completed or failed
    # task cannot remain labelled as processing forever.
    runtime_ids = {
        task["task_id"] for task in runtime_tasks
        if isinstance(task, dict) and _valid_task_id(task.get("task_id"))
    }
    for task_id in active_tasks:
        if not _valid_task_id(task_id) or task_id in runtime_ids:
            continue
        try:
            task = sm.state.get_task(task_id)
        except Exception as e:
            logger.warning(f"failed to load active task {task_id}: {e}")
            continue
        if task:
            runtime_tasks.append(task)

    for task in runtime_tasks:
        if not isinstance(task, dict):
            continue
        task_id = task.get("task_id", "")
        if not _valid_task_id(task_id):
            continue

        task_path = (task_directory(task_id) or "") if include_history else ""
        history_task = history_tasks.get(task_id, {})
        video_file = ""
        if task_path:
            video_files = task.get("videos")
            candidates = video_files if isinstance(video_files, (list, tuple)) else ()
            video_file = next((
                path for candidate in (*candidates, history_task.get("video_file"))
                if (path := task_output_path(task_id, candidate)) and os.path.isfile(path)
            ), "")
        subject = (
            task.get("video_subject")
            or history_task.get("subject")
            or (task.get("script", "")[:40] if task.get("script") else "")
            or task_id
        )
        task_mtime = active_tasks.get(task_id, {}).get("mtime") or history_task.get(
            "mtime", 0
        )
        if task_path and os.path.isdir(task_path):
            try:
                task_mtime = os.path.getmtime(task_path)
            except OSError:
                # Another session can delete this directory between isdir and
                # getmtime. Keep rendering the persisted task state.
                pass

        history_tasks[task_id] = {
            "task_id": task_id,
            "subject": subject,
            "state": task.get("state"),
            "cross_post_state": task.get("cross_post_state"),
            "progress": int(task.get("progress", 0) or 0),
            "mtime": task_mtime,
            "task_path": task_path,
            "video_file": video_file,
            "source": "runtime",
        }

    for task_id, active_task in active_tasks.items():
        if not _valid_task_id(task_id):
            continue
        history_task = history_tasks.get(task_id, {})
        if history_task and _task_state_filter_key(history_task) in {
            "complete",
            "failed",
        }:
            # 会话中的 active 标记只负责覆盖任务刚提交到状态存储前的极短窗口。
            # 后台任务结束后必须以真实终态为准，不能把失败任务重新显示为生成中。
            continue

        task_path = (task_directory(task_id) or "") if include_history else ""
        history_tasks[task_id] = {
            "task_id": task_id,
            "subject": active_task.get("subject")
            or history_task.get("subject")
            or task_id,
            "state": const.TASK_STATE_PROCESSING,
            "progress": history_task.get("progress", 0),
            "mtime": active_task.get("mtime")
            or history_task.get("mtime", datetime.now().timestamp()),
            "task_path": task_path,
            "video_file": history_task.get("video_file", ""),
            "source": "active",
        }

    tasks = list(history_tasks.values())
    return sorted(tasks, key=lambda item: item["mtime"], reverse=True)[:limit]


def _count_processing_tasks(tasks):
    # 顶部任务管理入口只需要展示“生成中”任务数量。
    # 这里复用内部状态 key 判断，避免依赖多语言展示文案导致不同语言下统计不一致。
    processing_task_ids = {
        task["task_id"]
        for task in tasks
        if _task_state_filter_key(task) == "processing"
    }
    return len(processing_task_ids)


def _build_video_download_name(subject, index, total):
    """根据视频主题生成跨平台安全的下载文件名。"""
    safe_subject = _DOWNLOAD_FILENAME_INVALID_PATTERN.sub(" ", str(subject or ""))
    safe_subject = re.sub(r"\s+", " ", safe_subject).strip(" .")[:80].rstrip(" .")
    if not safe_subject:
        safe_subject = "video"
    # Win32 在识别设备名时会忽略扩展名前的尾随空格和句点。与背景音乐上传
    # 的现有规则保持一致，避免 ``CON .topic`` 绕过保留名保护。
    windows_basename = safe_subject.split(".", 1)[0].rstrip(" .").upper()
    if windows_basename in _WINDOWS_RESERVED_FILENAMES:
        safe_subject = f"_{safe_subject}"

    suffix = f"-{index}" if total > 1 else ""
    return f"{safe_subject}{suffix}.mp4"
