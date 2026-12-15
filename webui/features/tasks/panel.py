"""Task-manager popover, history sections, paging and confirmation controls."""

import os
import time

import streamlit as st

from app import paths
from app.models import const
from app.services import task as tm
from webui.features.tasks.actions import delete_task, open_task_path, open_task_video, render_task_video_preview
from webui.features.tasks.history import (
    _active_generation_tasks, _collect_task_summaries, _count_processing_tasks, _format_task_subject,
    _format_task_time, _normalize_task_state, _scan_history_tasks, _task_state_filter_key, task_output_path,
)
from webui.features.tasks.manager import task_page
from webui.features.tasks.restore_panel import queue_task_restore
from webui.settings.system import open_desktop_storage_folder


def _task_state_label(state, has_video, *, tr):
    normalized_state = _normalize_task_state(state)
    if normalized_state == const.TASK_STATE_COMPLETE:
        return tr("Task Status Complete")
    if normalized_state == const.TASK_STATE_FAILED:
        return tr("Task Status Failed")
    if normalized_state == const.TASK_STATE_PROCESSING:
        return tr("Task Status Processing")
    if has_video:
        return tr("Task Status Complete")
    return tr("Task Status History")



def _task_manager_label(processing_count, *, tr):
    label = tr("Task Manager")
    if processing_count <= 0:
        return label
    return f"{label} · {processing_count}"



def _render_task_table(filtered_tasks, key_prefix, *, tr, is_desktop):
    with st.container(key=f"task_table_header_{key_prefix}"):
        header_cols = st.columns([1.1, 1.7, 3.0, 0.8, 1.6], vertical_alignment="center")
        header_cols[0].caption(tr("Task Status"))
        header_cols[1].caption(tr("Task Updated At"))
        header_cols[2].caption(tr("Task Subject"))
        header_cols[3].caption(tr("Task Progress"))
        header_cols[4].caption(tr("Task Actions"))

    if not filtered_tasks:
        st.info(tr("No Tasks Match Filter"))
        return

    page_key = f"task_manager_page_{key_prefix}"
    visible_tasks, page, page_count = task_page(
        filtered_tasks, st.session_state.get(page_key, 0)
    )
    st.session_state[page_key] = page
    list_height = min(390, max(96, len(visible_tasks) * 58))
    with st.container(height=list_height, border=False):
        for task in visible_tasks:
            task_id = task["task_id"]
            video_path = task_output_path(task_id, task["video_file"])
            has_video = bool(video_path and os.path.isfile(video_path))
            is_processing = _task_state_filter_key(task) == "processing"
            is_busy = is_processing or tm.is_task_busy(task)
            manifest = (
                task_output_path(task_id, os.path.join(task["task_path"], "script.json"))
                if task["task_path"] else None
            )
            has_restore_data = bool(manifest and os.path.isfile(manifest))
            safe_task_key = "".join(ch if ch.isalnum() else "_" for ch in task_id)[:40]

            # 使用 Streamlit 原生 bordered container + columns 保留每行操作。
            # 相比自定义 HTML/CSS 表格，这种方式对 Streamlit 版本变更更稳；
            # 相比 dataframe，又能保留播放、打开目录、删除等行内动作。
            with st.container(
                key=f"task_row_{key_prefix}_{safe_task_key}", border=True
            ):
                row_cols = st.columns(
                    [1.1, 1.7, 3.0, 0.8, 1.6],
                    vertical_alignment="center",
                )
                row_cols[0].write(_task_state_label(task["state"], has_video, tr=tr))
                row_cols[1].write(_format_task_time(task["mtime"]))
                row_cols[2].write(_format_task_subject(task["subject"]))
                row_cols[3].write(f"{task['progress']}%")

                action_cols = row_cols[4].columns(
                    4,
                    vertical_alignment="center",
                    gap="small",
                )
                with action_cols[0]:
                    play_label = tr("Play")
                    if st.button(
                        play_label,
                        key=f"play_task_{key_prefix}_{task_id}",
                        use_container_width=True,
                        icon=":material/play_arrow:",
                        help=play_label,
                        disabled=not has_video,
                    ):
                        open_task_video(task_id, video_path)

                with action_cols[1]:
                    open_label = tr("Open Task Folder")
                    if st.button(
                        open_label,
                        key=f"open_task_{key_prefix}_{task_id}",
                        use_container_width=True,
                        icon=":material/folder_open:",
                        help=open_label,
                    ):
                        open_task_path(
                            task_id, task["task_path"],
                            tr=tr,
                            open_desktop_folder=(lambda path: open_desktop_storage_folder(path, tr=tr)) if is_desktop else None,
                        )

                with action_cols[2]:
                    restore_label = tr("Regenerate Task")
                    if st.button(
                        restore_label,
                        key=f"restore_task_{key_prefix}_{task_id}",
                        use_container_width=True,
                        icon=":material/replay:",
                        help=restore_label,
                        disabled=is_processing or not has_restore_data,
                    ):
                        queue_task_restore(task_id)

                with action_cols[3]:
                    delete_label = tr("Delete Task")
                    delete_help = (
                        f"{delete_label} ({tr('Task Status Processing')})"
                        if is_busy
                        else delete_label
                    )
                    st.button(
                        delete_label,
                        key=f"delete_task_{key_prefix}_{task_id}",
                        use_container_width=True,
                        icon=":material/delete:",
                        help=delete_help,
                        disabled=is_busy,
                        on_click=_request_task_deletion,
                        args=(task,),
                    )

    if page_count > 1:
        previous, indicator, following = st.columns([1, 2, 1], vertical_alignment="center")
        previous.button(
            tr("Task Previous Page"), key=f"task_previous_{key_prefix}",
            disabled=page == 0, width="stretch",
            on_click=st.session_state.update, args=({page_key: page - 1},),
        )
        indicator.caption(tr("Task Page Summary").format(
            page=page + 1, pages=page_count, total=len(filtered_tasks),
        ))
        following.button(
            tr("Task Next Page"), key=f"task_next_{key_prefix}",
            disabled=page + 1 == page_count, width="stretch",
            on_click=st.session_state.update, args=({page_key: page + 1},),
        )



def _request_task_deletion(task):
    # Record intent only. Never remove files from a row-button callback.
    st.session_state["task_delete_candidate"] = {
        key: task[key] for key in ("task_id", "task_path", "state", "subject")
    }



def _render_task_delete_confirmation(*, tr):
    candidate = st.session_state.get("task_delete_candidate")
    if not candidate:
        return
    with st.container(border=True):
        st.warning(tr("Task Delete Confirmation"))
        st.write(_format_task_subject(candidate["subject"], max_length=80))
        cancel, confirm = st.columns(2)
        cancel.button(
            tr("Cancel"), key="cancel_task_delete", width="stretch",
            on_click=st.session_state.pop, args=("task_delete_candidate", None),
        )
        if confirm.button(
            tr("Delete Task"), key="confirm_task_delete", type="primary", width="stretch",
        ):
            if delete_task(
                candidate["task_id"], candidate["task_path"], candidate["state"]
            ):
                st.session_state.pop("task_delete_candidate", None)
                st.session_state.pop("task_manager_history_snapshot", None)
                st.session_state.pop("task_manager_count_snapshot", None)
                st.toast(tr("Task Deleted"))
                st.rerun()
            else:
                st.error(tr("Task Delete Failed"))



def _render_task_manager_panel(tasks=None, *, tr, is_desktop):
    if is_desktop and st.button(tr("Open Storage Folder"), key="open_desktop_storage"):
        open_desktop_storage_folder(paths.storage_root(), tr=tr)
    tasks = tasks if tasks is not None else _collect_task_summaries(limit=None)
    _render_task_delete_confirmation(tr=tr)
    if not tasks:
        st.info(tr("No Tasks Yet"))
        return

    # Streamlit 1.59 支持有状态 Tabs 的惰性渲染。切换时只重新构建当前列表，
    # 避免定时 Fragment 每两秒重复创建四套任务行和操作按钮。
    status_tabs = [
        ("all", tr("All Tasks")),
        ("processing", tr("Task Status Processing")),
        ("complete", tr("Task Status Complete")),
        ("failed", tr("Task Status Failed")),
    ]
    tabs = st.tabs(
        [label for _, label in status_tabs],
        key="task_manager_status_tabs",
        on_change="rerun",
    )
    for (status_key, _), tab in zip(status_tabs, tabs):
        if not tab.open:
            continue
        with tab:
            filtered_tasks = [
                task
                for task in tasks
                if status_key == "all" or _task_state_filter_key(task) == status_key
            ]
            _render_task_table(filtered_tasks, status_key, tr=tr, is_desktop=is_desktop)

    render_task_video_preview(tr=tr)



def _task_manager_history_snapshot():
    # Only called while the panel is open. Short-lived snapshots avoid reopening
    # every manifest on each progress tick; closing the panel drops the cache.
    now = time.monotonic()
    cached = st.session_state.get("task_manager_history_snapshot")
    if cached is None or now - cached[0] >= 10:
        cached = (now, _scan_history_tasks(limit=None))
        st.session_state["task_manager_history_snapshot"] = cached
    return cached[1]



def _task_manager_processing_count():
    now = time.monotonic()
    active_ids = tuple(sorted(_active_generation_tasks()))
    cached = st.session_state.get("task_manager_count_snapshot")
    if cached is None or cached[1] != active_ids or now - cached[0] >= 5:
        count = _count_processing_tasks(
            _collect_task_summaries(limit=None, include_history=False)
        )
        cached = (now, active_ids, count)
        st.session_state["task_manager_count_snapshot"] = cached
    return cached[2]



@st.fragment(run_every="2s")
def render_task_manager_entry(*, tr, is_desktop):
    key = f"task_manager_popover_{st.session_state.get('task_manager_popover_nonce', 0)}"
    was_open = st.session_state.get(key, False)
    # A stateful popover's identity includes its label. Keep it stable while
    # open so a task finishing does not collapse the list or lose keyboard focus.
    if was_open and "task_manager_open_label" in st.session_state:
        label = st.session_state["task_manager_open_label"]
    else:
        label = _task_manager_label(_task_manager_processing_count(), tr=tr)
        st.session_state["task_manager_open_label"] = label
    with st.container(key="task_manager_entry", width="content"):
        panel = st.popover(label, width="content", key=key, on_change="rerun")
        if panel.open:
            with panel:
                _render_task_manager_panel(_collect_task_summaries(
                    limit=None, history_snapshot=_task_manager_history_snapshot(),
                ), tr=tr, is_desktop=is_desktop)
        else:
            st.session_state.pop("task_manager_history_snapshot", None)
            st.session_state.pop("task_delete_candidate", None)
