"""Generation button, local restore warnings and result placement."""

from uuid import uuid4

import streamlit as st

from app.services import webui_task
from webui.features.generation.run_view import current_generation_task_id, generation_is_busy, render_current_generation_task
from webui.features.generation.submission import submit_generation_from_webui
from webui.features.tasks.history import _add_active_generation_task
from webui.features.tasks.restore import _get_unmet_restore_upload_requirements
from webui.settings.transfer import _render_settings_transfer


def prepare_generation_task():
    # st.button 的 on_click 会在页面脚本重新执行前触发。这里提前生成任务 ID，
    # 顶部任务管理入口就能在同一次 rerun 中显示“生成中”数量。
    current_id = current_generation_task_id()
    if current_id and webui_task.is_generation_active(current_id):
        st.session_state["pending_generation_task_id"] = current_id
        return
    task_id = str(uuid4())
    st.session_state["pending_generation_task_id"] = task_id
    subject = st.session_state.get("video_subject") or st.session_state.get(
        "video_script"
    )
    _add_active_generation_task(task_id, subject=subject)



def render_generation_controls(
    params, uploaded_files, uploaded_audio_file, uploaded_bgm_file, voice_mode, *,
    tr, provider_labels, render_onboarding_tour,
):
    """
    校验生成依赖、提交任务，并渲染日志与成片结果。

    返回本次页面执行是否成功提交了新任务。提交前已经请求非阻塞保存，调用方
    据此跳过页面末尾的重复请求。主脚本必须及时结束，定时 Fragment 才能持续
    刷新进度和任务日志。
    """
    restore_upload_requirements = st.session_state.get(
        "task_restore_upload_requirements", {}
    )
    has_local_materials = bool(
        uploaded_files
        or st.session_state.get("local_video_materials", [])
        or st.session_state.get("episode_video_materials", [])
    )
    has_custom_audio = bool(uploaded_audio_file)
    unmet_restore_requirements = _get_unmet_restore_upload_requirements(
        restore_upload_requirements,
        video_source=params.video_source,
        voice_name=params.voice_name or "",
        has_local_materials=has_local_materials,
        has_custom_audio=has_custom_audio,
        voice_mode=voice_mode,
    )
    if "local_materials" in unmet_restore_requirements:
        st.warning(tr("Task Restore Local Materials Warning"))
    if "custom_audio" in unmet_restore_requirements:
        st.warning(tr("Task Restore Custom Audio Warning"))
    if restore_upload_requirements and not unmet_restore_requirements:
        # 用户已重新上传文件，或主动切换了素材来源/音色。此时历史任务的上传依赖
        # 已经得到明确处理，清除标记，避免后续普通生成继续显示旧提示。
        st.session_state.pop("task_restore_upload_requirements", None)

    _render_settings_transfer(params, tr=tr)

    generation_busy = generation_is_busy(current_generation_task_id())
    start_button = st.button(
        tr("Generate Video"),
        use_container_width=True,
        type="primary",
        key="generate_video_button",
        on_click=prepare_generation_task,
        disabled=generation_busy,
    )
    render_onboarding_tour()
    if start_button:
        submit_generation_from_webui(
            params, uploaded_files, uploaded_audio_file, uploaded_bgm_file, voice_mode,
            has_local_materials=has_local_materials,
            unmet_restore_requirements=unmet_restore_requirements, tr=tr,
        )

    render_current_generation_task(tr=tr, provider_labels=provider_labels)
    return start_button
