"""Status polling, recovery, and the generated-video result area."""

import mimetypes
import os
import webbrowser
from collections.abc import Mapping
from pathlib import Path
from uuid import UUID

import streamlit as st
from loguru import logger

from app.config import config
from app.models import const
from app.services import state as sm, webui_task
from webui.core.widgets import stable_selectbox
from webui.features.generation.panel import (
    _render_generation_activity, _render_generation_header, _render_generation_logs, _render_generation_summary,
)
from webui.features.generation.progress import activity_of
from webui.features.tasks.actions import read_task_video
from webui.features.tasks.history import (
    _build_video_download_name, _normalize_task_state, _remove_active_generation_task, task_directory, task_output_path,
)


_LAST_PROGRESS_SNAPSHOT = "last_generation_progress_snapshot"


def open_task_folder(task_id):
    try:
        # task_id 应始终是服务端生成的 UUID。这里先做格式校验，避免异常值
        # 通过路径拼接访问任务目录之外的位置，也避免后续打开目录时触发
        # 平台 shell 对特殊字符的解释。
        normalized_task_id = str(UUID(str(task_id)))
        path = task_directory(normalized_task_id)
        if path is None:
            logger.warning("invalid task folder path")
            return

        if os.path.isdir(path):
            webbrowser.open(Path(path).as_uri())
    except Exception as e:
        logger.exception(f"failed to open task folder: task_id={task_id}, error={e}")



def current_generation_task_id():
    """URL 只保存本地任务 ID，让刷新/重连恢复原任务，不保存配置或凭据。"""
    task_id = st.session_state.get("current_generation_task_id", "")
    if not task_id:
        try:
            task_id = str(UUID(st.query_params.get("generation_task", "")))
        except (ValueError, TypeError, AttributeError):
            return ""
        st.session_state["current_generation_task_id"] = task_id
    return task_id



def generation_is_busy(task_id):
    if not task_id:
        return False
    if webui_task.is_generation_active(task_id):
        return True
    try:
        task = sm.state.get_task(task_id)
    except Exception:
        # 查询异常时不能把“状态未知”当作已完成而放开重复提交。
        return True
    return _normalize_task_state((task or {}).get("state")) == const.TASK_STATE_PROCESSING



def render_generation_task_snapshot(task_id, task, *, tr, provider_labels):
    """根据状态存储中的快照渲染进度、失败原因或最终成片。"""
    if task and task.get("task_id", task_id) != task_id:
        with st.container(border=True):
            st.warning(tr("Generated Video Files Unavailable"))
        return
    if not task:
        with st.container(border=True, key="generation_status", gap="xxsmall"):
            _render_generation_header(tr("Generating Video"))
            _render_generation_logs(task_id, tr=tr)
        return

    state = _normalize_task_state(task.get("state"))
    if state == const.TASK_STATE_PROCESSING:
        with st.container(border=True, key="generation_status", gap="xxsmall"):
            _render_generation_activity(task, tr=tr, provider_labels=provider_labels)
            _render_generation_logs(task_id, tr=tr)
        return

    video_files = task.get("videos")
    if not isinstance(video_files, (list, tuple)):
        video_files = []
    if state == const.TASK_STATE_FAILED:
        error = str(task.get("error") or "").strip()
        error_key = task.get("error_key")
        error_params = task.get("error_params") or {}
        if (
            isinstance(error_key, str)
            and error_key.startswith("codex.")
            and isinstance(error_params, Mapping)
        ):
            error = tr(error_key).format(**error_params)
        elif (
            isinstance(error_key, str)
            and error_key.startswith("aigei.")
            and isinstance(error_params, Mapping)
        ):
            error = tr(error_key)
            if request_id := error_params.get("request_id"):
                error += f" ({tr('Aigei Request ID')} {request_id})"
        message = tr("Video Generation Failed")
        with st.container(border=True, key="generation_status", gap="xxsmall"):
            _render_generation_summary(task, state, title=message, tr=tr, provider_labels=provider_labels)
            if error:
                st.error(error)
            if activity_of(task).get("remote_id"):
                st.warning(tr("Generation Existing Task Hint"))
            _render_generation_logs(task_id, tr=tr)
        if not video_files:
            return
    elif state != const.TASK_STATE_COMPLETE or not video_files:
        with st.container(border=True, key="generation_status", gap="xxsmall"):
            st.error(tr("Video Generation Failed"))
            _render_generation_logs(task_id, tr=tr)
        return
    else:
        with st.container(border=True, key="generation_status", gap="xxsmall"):
            _render_generation_summary(
                task, state, title=tr("Video Generation Completed"), tr=tr, provider_labels=provider_labels,
            )
            _render_generation_logs(task_id, tr=tr)
    for warning in task.get("warnings") or []:
        if isinstance(warning, Mapping) and warning.get("code") == "batch_materials_reused":
            st.warning(
                tr("Batch Material Reuse Warning").format(
                    index=warning.get("video_index", ""), count=warning.get("count", 0)
                )
            )
        elif isinstance(warning, Mapping) and warning.get("code") == "sonilo_bgm_failed":
            st.warning(
                tr("Sonilo BGM Fallback Warning").format(
                    index=warning.get("video_index", "")
                )
            )
        elif (
            isinstance(warning, Mapping)
            and warning.get("code") == "elevenlabs_bgm_failed"
        ):
            st.warning(
                tr("ElevenLabs BGM Fallback Warning").format(
                    index=warning.get("video_index", "")
                )
            )
        elif isinstance(warning, Mapping) and warning.get("code") == "useapi_bgm_failed":
            st.warning(
                tr("useapi.net BGM Fallback Warning").format(
                    index=warning.get("video_index", "")
                )
            )
        else:
            st.warning(str(warning))

    available_videos = [
        (index, path)
        for index, url in enumerate(video_files)
        if (path := task_output_path(task_id, url)) and os.path.isfile(path)
    ]
    available_indices = {index for index, _ in available_videos}
    for index, url in enumerate(video_files):
        if index in available_indices:
            continue
        logger.warning(
            f"generated video is unavailable: "
            f"task_id={task_id}, video_file={url}"
        )

    try:
        if not available_videos:
            st.warning(tr("Generated Video Files Unavailable"))
        else:
            # Preserve the immediate single-video preview. For batches, use
            # one player instead of loading every output into Streamlit media
            # storage on every page rerun. Keep every download action visible.
            player_cols = st.columns(3)
            with player_cols[1]:
                videos_by_index = dict(available_videos)
                selected_index = available_videos[0][0]
                if len(available_videos) > 1:
                    selected_index = stable_selectbox(
                        tr("Preview Generated Video"),
                        options=list(videos_by_index),
                        default_value=selected_index,
                        key=f"generated_video_preview_{task_id}",
                        format_func=lambda index: tr("Generated Video Item").format(index=index + 1),
                    )
                st.video(videos_by_index[selected_index])
                for video_index, url in available_videos:
                    download_label = tr("Download Video")
                    if len(video_files) > 1:
                        download_label = f"{download_label} {video_index + 1}"
                    download_name = _build_video_download_name(
                        task.get("video_subject"),
                        video_index + 1,
                        len(video_files),
                    )
                    # Streamlit 1.66 supports deferred downloads. A rerun no
                    # longer reads every output a second time for its button.
                    st.download_button(
                        download_label,
                        data=lambda owner=task_id, path=url: read_task_video(owner, path),
                        file_name=download_name,
                        mime=mimetypes.guess_type(url)[0] or "video/mp4",
                        key=f"download_generated_video_{task_id}_{video_index}",
                        icon=":material/download:",
                        on_click="ignore",
                        use_container_width=True,
                    )
    except Exception as exc:
        logger.exception(
            f"failed to render generated video preview: task_id={task_id}, "
            f"video_files={video_files}, error={exc}"
        )

    if (
        state == const.TASK_STATE_COMPLETE
        and st.session_state.get("handled_generation_task_id") != task_id
    ):
        # Fragment 可能重复渲染同一个完成任务。无论是否开启自动打开目录，
        # 每个任务都只处理一次完成事件，避免重复弹出资源管理器或重复写入日志。
        st.session_state["handled_generation_task_id"] = task_id
        if config.ui.get("open_task_folder_on_completion", True):
            open_task_folder(task_id)
        logger.info(f"{tr('Video Generation Completed')}: task_id={task_id}")



@st.fragment(run_every=webui_task.TASK_LOG_REFRESH_INTERVAL_SECONDS)
def render_running_generation_task(task_id, *, tr, provider_labels):
    """只在任务运行期间轮询；结束后切回静态结果，停止不必要的定时刷新。"""
    try:
        task = sm.state.get_task(task_id)
    except Exception as exc:
        logger.exception(
            f"failed to query WebUI generation task: task_id={task_id}, error={exc}"
        )
        last_task_id, last_task = st.session_state.get(_LAST_PROGRESS_SNAPSHOT, (None, None))
        if last_task_id == task_id:
            # 状态读取异常时沿用本会话最后一次已知进度，保留日志和远端 ID 的操作入口。
            render_generation_task_snapshot(task_id, last_task, tr=tr, provider_labels=provider_labels)
        st.warning(tr("Generation Status Unavailable"))
        return

    state = _normalize_task_state((task or {}).get("state"))
    if task and state == const.TASK_STATE_PROCESSING and task.get("task_id", task_id) == task_id:
        st.session_state[_LAST_PROGRESS_SNAPSHOT] = (task_id, task)
    else:
        st.session_state.pop(_LAST_PROGRESS_SNAPSHOT, None)
    if not task and not webui_task.is_generation_active(task_id):
        st.warning(tr("Generation Task Unavailable"))
        return
    if state in {const.TASK_STATE_COMPLETE, const.TASK_STATE_FAILED}:
        _remove_active_generation_task(task_id)
        # 完整页面脚本现在没有耗时生成逻辑，可以安全 rerun 并把结果改为静态
        # 渲染。这样任务结束后不会让浏览器永久保留一个两秒轮询的 Fragment。
        st.rerun(scope="app")

    render_generation_task_snapshot(task_id, task, tr=tr, provider_labels=provider_labels)
    if not webui_task.is_generation_active(task_id):
        # 持久状态可能属于重启前或另一服务进程，不能断言远端任务已停止。
        # 只允许解除当前页面的跟踪，不取消任务、不改写其真实状态。
        st.warning(tr("Generation Untracked Worker Hint"))
        if st.button(tr("Stop Tracking Generation"), key=f"stop_tracking_generation_{task_id}"):
            _remove_active_generation_task(task_id)
            st.session_state["current_generation_task_id"] = ""
            st.query_params.pop("generation_task", None)
            st.rerun(scope="app")



def render_current_generation_task(*, tr, provider_labels):
    """在生成按钮下方恢复当前页面最近提交任务的可查询 UI。"""
    task_id = current_generation_task_id()
    if not task_id:
        st.session_state.pop(_LAST_PROGRESS_SNAPSHOT, None)
        return

    last_task_id, _ = st.session_state.get(_LAST_PROGRESS_SNAPSHOT, (None, None))
    if last_task_id != task_id:
        st.session_state.pop(_LAST_PROGRESS_SNAPSHOT, None)

    try:
        task = sm.state.get_task(task_id)
    except Exception as exc:
        logger.exception(
            f"failed to query current WebUI task: task_id={task_id}, error={exc}"
        )
        # 即使首次读取失败，也要注册 Fragment，让状态后端恢复后自动继续。
        render_running_generation_task(task_id, tr=tr, provider_labels=provider_labels)
        return

    if not task and not webui_task.is_generation_active(task_id):
        st.session_state.pop(_LAST_PROGRESS_SNAPSHOT, None)
        st.warning(tr("Generation Task Unavailable"))
        return
    state = _normalize_task_state((task or {}).get("state"))
    if state in {const.TASK_STATE_COMPLETE, const.TASK_STATE_FAILED}:
        st.session_state.pop(_LAST_PROGRESS_SNAPSHOT, None)
        _remove_active_generation_task(task_id)
        render_generation_task_snapshot(task_id, task, tr=tr, provider_labels=provider_labels)
        return

    render_running_generation_task(task_id, tr=tr, provider_labels=provider_labels)
