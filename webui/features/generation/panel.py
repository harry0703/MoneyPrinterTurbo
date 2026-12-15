"""Generation status and diagnostic rendering; no task submission or polling."""

import html
import time

import streamlit as st

from app.config import config
from app.models import const
from app.services import webui_task
from webui.features.generation.progress import (
    activity_of, elapsed_text, generation_steps, last_successful_check_age, reported_progress,
)


_PHASE_TITLES = {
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

_COPY_REMOTE_ID = """
<script>
{
    const row = document.currentScript.parentElement;
    const id = row.querySelector("code");
    const button = row.querySelector("button");
    const icon = button.firstElementChild;
    const feedback = row.querySelector('[role="status"]');
    let reset;
    button.addEventListener("click", async () => {
        let copied = false;
        try {
            await navigator.clipboard.writeText(id.textContent);
            copied = true;
        } catch {
            // 非安全上下文或剪贴板权限受限时，尝试复制选区。
            const selection = window.getSelection();
            if (selection) {
                const range = document.createRange();
                range.selectNodeContents(id);
                selection.removeAllRanges();
                selection.addRange(range);
                try { copied = document.execCommand("copy"); } catch {}
                if (copied) selection.removeAllRanges();
            }
        }
        feedback.textContent = copied ? button.dataset.copied : button.dataset.copyFailed;
        button.title = feedback.textContent;
        icon.textContent = copied ? "✓" : "!";
        clearTimeout(reset);
        reset = setTimeout(() => {
            feedback.textContent = "";
            button.title = button.getAttribute("aria-label");
            icon.textContent = "⧉";
        }, 2000);
    });
}
</script>
"""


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
    """保留阶段顺序和可读状态，已完成阶段用勾选表示。"""
    statuses = {
        "done": ("✓", "Task Status Complete"),
        "active": ("", "Task Status Processing"),
        "pending": ("○", "Generation Step Pending"),
        "skipped": ("–", "Generation Step Skipped"),
        "failed": ("!", "Task Status Failed"),
    }
    items = []
    for label_key, status in generation_steps(task, state):
        symbol, status_key = statuses[status]
        label = html.escape(tr(label_key))
        state_label = html.escape(tr(status_key))
        current = ' aria-current="step"' if status == "active" else ""
        state_class = "mpt-generation-step__failure" if status == "failed" else "mpt-generation-visually-hidden"
        items.append(
            f'<li class="mpt-generation-step is-{status}"{current}>'
            f'<span class="mpt-generation-step__icon" aria-hidden="true">{symbol}</span>'
            f'<span class="mpt-generation-step__name">{label} '
            f'<span class="{state_class}">{state_label}</span></span></li>'
        )
    st.html('<ol class="mpt-generation-steps" role="list">' + "".join(items) + '</ol>')


def _render_generation_header(title, *, progress=None, status=""):
    percentage = (
        f'<span class="mpt-generation-percent" aria-hidden="true">{progress}%</span>'
        if progress is not None else ""
    )
    st.html(
        f'<div class="mpt-generation-header {status}">'
        f'<h3>{html.escape(title)}</h3>{percentage}</div>'
    )


def _render_generation_summary(task, state, *, title, tr, provider_labels):
    progress = reported_progress(task)
    show_progress = state != const.TASK_STATE_FAILED or progress < 100
    status = {const.TASK_STATE_COMPLETE: "is-complete", const.TASK_STATE_FAILED: "is-failed"}.get(state, "")
    _render_generation_header(title, progress=progress if show_progress else None, status=status)
    if show_progress:
        st.progress(progress)
    _render_generation_steps(task, state, tr=tr)
    _render_generation_metadata(task, state, tr=tr, provider_labels=provider_labels)


def _render_generation_metadata(task, state, *, tr, provider_labels):
    activity = activity_of(task)
    now = time.time()
    items = []
    provider = activity.get("provider")
    if isinstance(provider, str) and provider:
        items.append(html.escape(provider_labels().get(provider, provider)))
    if state == const.TASK_STATE_PROCESSING:
        age = last_successful_check_age(activity, now)
        if age is not None:
            items.append(html.escape(tr("Generation Last Checked")).replace(
                "{seconds}", f'<span class="mpt-generation-age">{age}</span>',
            ))
    if elapsed := elapsed_text(task, state, now):
        items.append(html.escape(tr("Generation Elapsed").format(time=elapsed)))
    if items:
        st.html(
            '<div class="mpt-generation-meta">'
            + "".join(f"<span>{item}</span>" for item in items)
            + "</div>"
        )
    remote_id = activity.get("remote_id")
    if isinstance(remote_id, str) and remote_id:
        _render_remote_id(remote_id, tr=tr)


def _render_remote_id(remote_id, *, tr):
    # 状态刷新时 ID 元素不随读秒重建，复制反馈和键盘焦点可留在同一个按钮上。
    label = html.escape(tr("Generation Copy Remote ID"))
    copied = html.escape(tr("Generation Remote ID Copied"))
    failed = html.escape(tr("Generation Remote ID Copy Failed"))
    display = html.escape(tr("Generation Remote Task")).replace(
        "{task_id}", f"<code>{html.escape(remote_id)}</code>",
    )
    st.html(
        f'<div class="mpt-generation-remote"><span>{display}</span>'
        f'<button type="button" aria-label="{label}" title="{label}" '
        f'data-copied="{copied}" data-copy-failed="{failed}"><span aria-hidden="true">⧉</span></button>'
        f'<span class="mpt-generation-visually-hidden" role="status"></span>{_COPY_REMOTE_ID}</div>',
        unsafe_allow_javascript=True,
    )


def _render_generation_activity(task, *, tr, provider_labels):
    activity = activity_of(task)
    phase = activity.get("phase")
    title_key = _PHASE_TITLES.get(phase, "Generating Video") if isinstance(phase, str) else "Generating Video"
    _render_generation_summary(
        task, const.TASK_STATE_PROCESSING, title=tr(title_key), tr=tr, provider_labels=provider_labels,
    )
    if activity.get("retrying"):
        st.warning(tr("Generation Poll Retry Hint"))
    if phase in ("submitting", "remote_queued", "generating", "checking"):
        st.caption(tr("Generation Long Wait Hint"))
    if phase == "downloading" and activity.get("downloaded_bytes"):
        downloaded = activity["downloaded_bytes"] / (1024 * 1024)
        st.caption(tr("Generation Downloaded").format(size=f"{downloaded:.1f}"))
