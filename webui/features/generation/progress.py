"""Presentation-only projection of the video pipeline's reported task state."""

from collections.abc import Mapping
from math import isfinite

from app.models import const

# These milestones are published by task._run_pipeline after each stage.
# Rendering is complete only after the task enters its successful terminal state.
_STAGES = (
    ("preparing", "Generation Step Preparing", 10),
    ("script", "Generation Step Script", 10),
    ("terms", "Generation Step Terms", 20),
    ("audio", "Generation Step Audio", 30),
    ("subtitle", "Generation Step Subtitle", 40),
    ("materials", "Generation Step Materials", 50),
    ("rendering", "Generation Step Rendering", 101),
)
_STAGE_INDEX = {stage: index for index, (stage, _, _) in enumerate(_STAGES)}
_REMOTE_PHASES = frozenset({
    "submitting", "checking", "remote_queued", "generating",
    "generated", "downloading", "verifying",
})


def activity_of(task):
    activity = task.get("generation_activity")
    return activity if isinstance(activity, Mapping) else {}


def reported_progress(task):
    try:
        return max(0, min(100, int(task.get("progress") or 0)))
    except (TypeError, ValueError, OverflowError):
        return 0


def _timestamp(value):
    try:
        number = float(value)
        return number if isfinite(number) and number > 0 else None
    except (TypeError, ValueError, OverflowError):
        return None


def elapsed_text(task, state, now):
    """Use the real submission/start and terminal time, never a running clock on results."""
    start = _timestamp(task.get("generation_submitted_at")) or _timestamp(
        task.get("generation_started_at")
    )
    end = _timestamp(now) if state == const.TASK_STATE_PROCESSING else _timestamp(
        task.get("generation_finished_at")
    )
    if start is None or end is None or end < start:
        return None
    seconds = int(end - start)
    minutes, seconds = divmod(seconds, 60)
    return f"{minutes:02d}:{seconds:02d}"


def last_successful_check_age(activity, now):
    """只根据任务记录的成功查询时间计算显示值。"""
    confirmed = _timestamp(activity.get("confirmed_at"))
    return max(0, int(now - confirmed)) if confirmed is not None else None


def generation_steps(task, state):
    """Return (translation key, state) pairs; never invent provider percentages."""
    activity = activity_of(task)
    phase = activity.get("phase")
    pipeline_phase = activity.get("pipeline_phase") or phase
    progress = reported_progress(task)
    active = _STAGE_INDEX.get(pipeline_phase) if isinstance(pipeline_phase, str) else None
    # Old persisted remote activity lacks the parent stage. Only infer it for
    # the two known material/rendering ranges, not for arbitrary unknown phases.
    if active is None and isinstance(phase, str) and phase in _REMOTE_PHASES:
        if 40 <= progress < 50:
            active = _STAGE_INDEX["materials"]
        elif progress >= 50:
            active = _STAGE_INDEX["rendering"]
    if phase == "queued":
        active = None

    failure = task.get("failed_stage")
    failed = None
    if state == const.TASK_STATE_FAILED and isinstance(failure, str):
        failed = _STAGE_INDEX.get(
            {"preflight": "preparing", "video": "rendering"}.get(failure, failure)
        )
        # Unexpected pipeline exceptions retain the actual stage in activity.
        if failure == "pipeline" and active is not None:
            failed = active

    skipped = task.get("generation_skipped_stages")
    skipped = skipped if isinstance(skipped, (list, tuple)) else ()
    complete = state == const.TASK_STATE_COMPLETE and bool(task.get("videos"))

    result = []
    for index, (stage, label, milestone) in enumerate(_STAGES):
        if failed == index:
            status = "failed"
        elif stage in skipped:
            status = "skipped"
        elif complete:
            status = "done"
        elif failed is not None:
            status = "done" if index < failed else "pending"
        elif state == const.TASK_STATE_PROCESSING and active is not None:
            # A stage can report its upper progress bound before it finishes.
            # The published phase, not that percentage, controls the active row.
            status = "done" if index < active else "active" if index == active else "pending"
        elif progress >= milestone:
            status = "done"
        else:
            status = "pending"
        result.append((label, status))
    return result
