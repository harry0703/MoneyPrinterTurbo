"""WebUI task admission and handoff to the existing worker queue."""

import hashlib
import os
from uuid import uuid4

import streamlit as st
from loguru import logger

from app.config import config
from app.models.schema import MaterialInfo
from app.services import bgm as bgm_service, material_upload as material_upload_service, webui_task
from app.utils import utils
from webui.core.settings import _save_runtime_config
from webui.features.audio import CUSTOM_AUDIO_EXTENSIONS
from webui.features.audio.preview import get_reusable_full_voice_preview
from webui.features.generation.admission import GenerationAdmissionError, prepare_generation_inputs
from webui.features.generation.staging import build_uploaded_file_path, save_uploaded_local_materials, stage_task_audio
from webui.features.tasks.history import (
    _add_active_generation_task, _remove_active_generation_task, task_directory, task_output_path,
)


def _audio_upload_digest(stored_path, audio_bytes):
    extension = os.path.splitext(stored_path)[1]
    return f"{extension}:{hashlib.sha256(audio_bytes).hexdigest()}"


def stage_generation_uploads(
    task_id, params, uploaded_files, uploaded_audio_file, uploaded_bgm_file, voice_mode, *,
    tr, staged_task_audio=None, uploaded_audio_digests=None,
):
    if uploaded_bgm_file and bgm_service.should_use_bgm(
        params.bgm_type, params.bgm_volume
    ):
        try:
            saved_bgm_name = bgm_service.save_bgm_upload(
                uploaded_bgm_file.name, uploaded_bgm_file
            )
        except bgm_service.BgmUploadError as exc:
            _remove_active_generation_task(task_id)
            logger.warning(f"WebUI background music upload rejected: {str(exc)}")
            st.error(tr("Invalid Background Music"))
            st.stop()
        except bgm_service.BgmServiceError as exc:
            _remove_active_generation_task(task_id)
            logger.error(f"WebUI background music upload failed: {str(exc)}")
            st.error(tr("Background Music Validation Failed"))
            st.stop()
        # 保存成功后只把文件名写入任务参数。视频服务会在两个 BGM 白名单
        # 目录中重新解析，避免把服务器绝对路径持久化或展示给用户。
        params.bgm_file = saved_bgm_name
        if uploaded_audio_digests is not None:
            uploaded_audio_digests["bgm_file"] = _audio_upload_digest(
                saved_bgm_name, uploaded_bgm_file.getbuffer(),
            )
    elif uploaded_bgm_file:
        # 0 音量时视频服务不会使用任何 BGM，因此不再把已经预览的上传文件
        # 持久化到 storage。用户之后调高音量时可直接再次点击生成完成保存。
        params.bgm_file = ""

    if uploaded_audio_file:
        try:
            task_dir = task_directory(task_id)
            if task_dir is None:
                raise OSError("invalid task directory for audio upload")
            generated_path = build_uploaded_file_path(
                uploaded_audio_file,
                task_dir,
                CUSTOM_AUDIO_EXTENSIONS,
                "custom-audio",
            )
            # Voiceover uploads previously bypassed the same full-decode
            # and size checks used for background-music uploads. Validate
            # before storing or scheduling the generation task.
            bgm_service.validate_bgm_upload(
                uploaded_audio_file.name, uploaded_audio_file
            )
            # Staging resolves the configured storage root. Restore its
            # lexical prefix for the ownership check (the root can be a mount).
            custom_audio_path = task_output_path(
                task_id, os.path.join(task_dir, os.path.basename(generated_path))
            )
            if custom_audio_path is None:
                raise OSError("invalid task audio path")
            audio_bytes = uploaded_audio_file.getbuffer()
            stage_task_audio(custom_audio_path, audio_bytes)
            if staged_task_audio is not None:
                staged_task_audio.append(custom_audio_path)
            if uploaded_audio_digests is not None:
                uploaded_audio_digests["custom_audio_file"] = _audio_upload_digest(
                    custom_audio_path, audio_bytes,
                )
        except OSError as exc:
            _remove_active_generation_task(task_id)
            logger.error(f"failed to persist uploaded task audio: {exc}")
            st.error(tr("Video Generation Failed"))
            st.stop()
        except bgm_service.BgmUploadError as exc:
            _remove_active_generation_task(task_id)
            logger.warning(f"WebUI custom audio upload rejected: {exc}")
            st.error(str(exc))
            st.stop()
        except bgm_service.BgmServiceError as exc:
            _remove_active_generation_task(task_id)
            logger.error(f"WebUI custom audio validation failed: {exc}")
            st.error(str(exc))
            st.stop()
        except ValueError:
            _remove_active_generation_task(task_id)
            st.error(tr("Unsupported Upload File Type"))
            st.stop()
        params.custom_audio_file = custom_audio_path

    if uploaded_files:
        # 每次重新上传时都以本次选择的素材为准，避免旧素材不断重复追加。
        try:
            params.video_materials, persisted_local_materials = (
                save_uploaded_local_materials(uploaded_files)
            )
        except material_upload_service.MaterialUploadError as exc:
            _remove_active_generation_task(task_id)
            logger.warning(f"WebUI local material upload rejected: {exc}")
            st.error(str(exc))
            st.stop()
        except material_upload_service.MaterialServiceError as exc:
            _remove_active_generation_task(task_id)
            logger.error(f"WebUI local material upload failed: {exc}")
            st.error(str(exc))
            st.stop()
        # 将已上传并保存到本地的视频素材写入会话，供后续只改文案时直接复用。
        st.session_state["local_video_materials"] = persisted_local_materials
    elif (
        params.video_source == "local" and st.session_state["local_video_materials"]
    ):
        # 当用户没有重新上传文件时，复用最近一次已经保存到磁盘的本地素材列表。
        params.video_materials = []
        for material_entry in st.session_state["local_video_materials"]:
            m = MaterialInfo()
            m.provider = material_entry.get("provider", "local")
            m.url = material_entry.get("url", "")
            m.duration = material_entry.get("duration", 0)
            if m.url:
                params.video_materials.append(m)
    elif params.video_source == "episodes":
        # 下载型素材在面板里已经写入 storage/local_videos/episodes，这里只把
        # 会话中最近一次下载结果转换成任务素材；没有下载结果时阻止提交。
        episode_materials = st.session_state.get("episode_video_materials", [])
        if not episode_materials:
            _remove_active_generation_task(task_id)
            st.error(tr("Download Episodes First"))
            st.stop()
        params.video_materials = []
        for material_entry in episode_materials:
            m = MaterialInfo()
            m.provider = material_entry.get("provider", "local")
            m.url = material_entry.get("url", "")
            m.duration = material_entry.get("duration", 0) or 0
            if m.url:
                params.video_materials.append(m)

    reusable_voice_preview = get_reusable_full_voice_preview(
        params,
        voice_mode,
    )
    if reusable_voice_preview:
        # 试听缓存只存在当前 Streamlit 会话。提交前把音频写入目标任务目录，
        # 后台线程随后只读取任务自己的文件；即使页面 rerun、浏览器关闭或
        # 用户试听其它音色，也不会影响已经入队的生成任务。
        try:
            task_dir = task_directory(task_id)
            if task_dir is None:
                raise OSError("invalid task directory for audio preview")
            os.makedirs(task_dir, exist_ok=True)
            preview_audio_file = task_output_path(
                task_id, os.path.join(task_dir, f"preview-audio-{uuid4().hex}.mp3")
            )
            if preview_audio_file is None:
                raise OSError("invalid task audio path")
            stage_task_audio(preview_audio_file, reusable_voice_preview["audio_bytes"])
            if staged_task_audio is not None:
                staged_task_audio.append(preview_audio_file)
        except OSError as exc:
            _remove_active_generation_task(task_id)
            logger.error(f"failed to persist preview task audio: {exc}")
            st.error(tr("Video Generation Failed"))
            st.stop()
        reusable_voice_preview.pop("audio_bytes")
        reusable_voice_preview["audio_file"] = preview_audio_file
        logger.info(
            f"reuse full voice preview for task: "
            f"task_id={task_id}, duration={reusable_voice_preview['duration']:.2f}s"
        )

    return reusable_voice_preview


def submit_generation_from_webui(
    params, uploaded_files, uploaded_audio_file, uploaded_bgm_file, voice_mode, *,
    has_local_materials, unmet_restore_requirements, tr,
):
    """Respect consent, persist uploads, and only then hand work to the background queue."""
    _save_runtime_config()
    pending_task_id = st.session_state.get("pending_generation_task_id")
    if pending_task_id and webui_task.is_generation_active(pending_task_id):
        # A queued click can rejoin an already active task. Do not restage its
        # uploads or consume a new quote for work the worker already owns.
        st.session_state["current_generation_task_id"] = pending_task_id
        st.query_params["generation_task"] = pending_task_id
        st.rerun()
        return
    task_id = pending_task_id or str(uuid4())
    _add_active_generation_task(
        task_id,
        subject=params.video_subject or params.video_script or task_id,
    )

    try:
        provider_inputs = prepare_generation_inputs(
            params, voice_mode, has_local_materials=has_local_materials,
            has_custom_audio=bool(uploaded_audio_file),
            uploaded_audio_id=getattr(uploaded_audio_file, "file_id", None),
            unmet_restore_requirements=unmet_restore_requirements, tr=tr,
        )
    except GenerationAdmissionError as exc:
        _remove_active_generation_task(task_id)
        st.error(str(exc))
        st.stop()

    staged_task_audio = []
    uploaded_audio_digests = {}
    worker_owns_audio = False
    try:
        reusable_voice_preview = stage_generation_uploads(
            task_id, params, uploaded_files, uploaded_audio_file, uploaded_bgm_file,
            voice_mode, tr=tr, staged_task_audio=staged_task_audio,
            uploaded_audio_digests=uploaded_audio_digests,
        )

        try:
            st.toast(tr("Generating Video"))
            logger.info(tr("Start Generating Video"))
            logger.info(utils.to_json(params))
            submitted_task_id = webui_task.submit_generation(
                task_id=task_id,
                params=params,
                capture_logs=not config.ui.get("hide_log", False),
                voice_preview=reusable_voice_preview,
                uploaded_audio_digests=uploaded_audio_digests or None,
                **provider_inputs,
            )
        except Exception:
            _remove_active_generation_task(task_id)
            st.error(tr("Video Generation Failed"))
            st.stop()
            return

        worker_owns_audio = submitted_task_id == task_id
        if provider_inputs["loomloom_video_request"] is not None:
            # 一个报价只允许提交一次。后台请求自带稳定幂等 ID；提交成功后
            # 清除页面报价，下一次生成必须重新询价和确认。
            st.session_state["loomloom_video_batch"] = None
            st.session_state["loomloom_video_quote"] = None
            st.session_state["loomloom_video_input_signature"] = ""
            st.session_state["loomloom_video_client_request_id"] = ""
    finally:
        if not worker_owns_audio:
            # Only dispose of this attempt's task-local recordings. The BGM
            # library and saved local materials stay available for reuse.
            for path in staged_task_audio:
                owned_path = task_output_path(task_id, path)
                if owned_path is None:
                    logger.warning("skipped cleanup outside the generation task directory")
                    continue
                try:
                    os.unlink(owned_path)
                except FileNotFoundError:
                    pass
                except OSError as exc:
                    logger.warning(f"failed to remove unused task audio: {exc}")

    if isinstance(submitted_task_id, str) and submitted_task_id != task_id:
        _remove_active_generation_task(task_id)
        task_id = submitted_task_id
        _add_active_generation_task(task_id, subject=params.video_subject)
    st.session_state["current_generation_task_id"] = task_id
    st.query_params["generation_task"] = task_id
    logger.info(f"WebUI generation task submitted: task_id={task_id}")
    if webui_task.is_generation_active(task_id):
        st.rerun()
