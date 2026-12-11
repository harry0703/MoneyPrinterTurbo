"""Generation status and diagnostic rendering; no task submission or polling."""

import html
import time

import streamlit as st

from app.config import config
from app.models import const
from app.services import webui_task
from webui.features.generation.progress import activity_of, elapsed_text, generation_steps, reported_progress


def _render_generation_logs(task_id, *, tr):
    """渲染后台任务日志快照，不从工作线程访问 Streamlit 会话状态。"""
    if config.ui.get("hide_log", False):
        return

    # Key by task so a new generation starts collapsed. Lazy expansion avoids
    # transferring the entire bounded log buffer on each polling tick.
    logs = st.expander(
        tr("Generation Logs"), key=f"generation_logs_{task_id}",
        icon=":material/terminal:", on_change="rerun",
    )
    if logs.open:
        with logs:
            log_records = webui_task.get_task_logs(task_id)
            if log_records:
                st.code("\n".join(log_records), language=None, height=280, wrap_lines=True)
            else:
                st.caption(tr("Generation Logs Empty"))


def _render_generation_steps(task, state, *, tr):
    """A compact responsive stage list. Only escaped translation text enters HTML."""
    statuses = {
        "done": ("✓", "Task Status Complete"),
        "active": ("●", "Task Status Processing"),
        "pending": ("○", "Generation Step Pending"),
        "skipped": ("–", "Generation Step Skipped"),
        "failed": ("!", "Task Status Failed"),
    }
    items = []
    for label_key, status in generation_steps(task, state):
        symbol, status_key = statuses[status]
        label = html.escape(tr(label_key))
        state_label = html.escape(tr(status_key))
        items.append(
            f'<li class="mpt-generation-step is-{status}">'
            f'<span class="mpt-generation-step__icon" aria-hidden="true">{symbol}</span>'
            f'<span class="mpt-generation-step__name">{label}</span>'
            f'<span class="mpt-generation-step__state">{state_label}</span></li>'
        )
    st.markdown(
        '<ol class="mpt-generation-steps" role="list">' + "".join(items) + '</ol>',
        unsafe_allow_html=True,
    )


def _render_generation_summary(task, state, *, tr):
    progress = reported_progress(task)
    elapsed = elapsed_text(task, state, time.time())
    show_progress = state != const.TASK_STATE_FAILED or progress < 100
    if show_progress or elapsed is not None:
        with st.container(horizontal=True, horizontal_alignment="distribute",
                          vertical_alignment="center", gap="small"):
            if show_progress:
                st.markdown(f"**{tr('Task Progress')}: {progress}%**", width="content")
            if elapsed is not None:
                st.caption(tr("Generation Elapsed").format(time=elapsed), width="content")
    if show_progress:
        st.progress(progress)
    _render_generation_steps(task, state, tr=tr)


def _render_generation_activity(task, *, tr, provider_labels):
    activity = activity_of(task)
    phase = activity.get("phase", "")
    labels = {
        "queued": "Generation Waiting In Queue",
        "preparing": "Generation Preparing",
        "script": "Generation Writing Script",
        "terms": "Generation Preparing Terms",
        "audio": "Generation Preparing Audio",
        "subtitle": "Generation Preparing Subtitles",
        "materials": "Generation Preparing Materials",
        "submitting": "Generation Submitting",
        "checking": "Generation Checking",
        "remote_queued": "Generation Remote Queued",
        "generating": "Generation Remote Running",
        "generated": "Generation Remote Completed",
        "downloading": "Generation Downloading",
        "verifying": "Generation Verifying",
        "rendering": "Generation Rendering",
    }
    if not isinstance(phase, str):
        phase = ""
    st.markdown(f"**{tr(labels.get(phase, 'Generating Video'))}**")
    _render_generation_summary(task, const.TASK_STATE_PROCESSING, tr=tr)
    now = time.time()
    provider = activity.get("provider")
    if isinstance(provider, str) and provider:
        st.caption(provider_labels().get(provider, provider))
    if phase in {"submitting", "remote_queued", "generating", "checking"}:
        st.caption(tr("Generation Long Wait Hint"))
        if activity.get("retrying"):
            st.warning(tr("Generation Poll Retry Hint"))
        if activity.get("confirmed_at"):
            age = max(0, int(now - float(activity["confirmed_at"])))
            st.caption(tr("Generation Last Checked").format(seconds=age))
    if phase == "downloading" and activity.get("downloaded_bytes"):
        downloaded = activity["downloaded_bytes"] / (1024 * 1024)
        st.caption(tr("Generation Downloaded").format(size=f"{downloaded:.1f}"))
    if activity.get("remote_id"):
        st.caption(tr("Generation Remote Task").format(task_id=activity["remote_id"]))
