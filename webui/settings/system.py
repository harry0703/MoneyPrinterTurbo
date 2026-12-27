"""Interface, desktop storage, logging, and cache settings panels."""

import webbrowser
from datetime import datetime
from pathlib import Path

import streamlit as st

from app import desktop_storage, paths
from app.config import config
from app.services import cache_manager, webui_task
from app.utils.logging_utils import LOG_LEVELS, get_logging_options
from webui.core.settings import _save_runtime_config, _set_runtime_config
from webui.core.widgets import save_setting_from_widget


def format_file_size(size_bytes):
    """将字节数格式化为适合设置页展示的紧凑容量文本。"""
    size = float(max(0, size_bytes))
    units = ("B", "KB", "MB", "GB", "TB")
    for unit in units:
        # B/KB use integer rounding, MB+ use two decimals. Step to the next
        # unit when that rounding would display as 1024 of the current unit.
        label = f"{size:.0f}" if unit in ("B", "KB") else f"{size:.2f}"
        if float(label) < 1024 or unit == units[-1]:
            return f"{label} {unit}"
        size /= 1024
    return f"{size_bytes} B"


@st.cache_data(ttl=30, show_spinner=False)
def get_video_cache_stats_data(max_age_days=None):
    """
    短周期缓存目录统计，避免设置弹窗内普通控件交互反复扫描大量文件。

    缓存键包含清理天数，因此切换范围只会为每个范围扫描一次；主动刷新或清理
    完成后会显式清空，最多 30 秒的缓存不会影响实际删除时的二次扫描。

    这里只缓存纯 dict，而不是 VideoCacheStats 实例：st.cache_data 需要用 pickle
    序列化返回值，而 pickle 保存自定义类时按「模块名 + 类名」引用，并校验解析
    出来的类与实例的类是同一个对象。Streamlit 源码监视器在本地源码文件发生变化
    时（包含 Windows 上防病毒或索引器引起的偶发事件）会清空 sys.modules 中的
    被监视模块并重新导入；此时仍打开的设置弹窗（Dialog 继承 fragment 行为，
    内部交互不会重建 Main.py 顶层引用）持有的还是旧模块里的类，pickle 会抛
    PicklingError: it's not the same object as ...，并被 Streamlit 包装成
    UnserializableReturnValueError（对应 Streamlit 官方 issue #14593 的已知缺陷）。
    纯 dict 按值序列化、不含类引用，因此不受模块重新导入影响。
    """
    stats = cache_manager.get_video_cache_stats(max_age_days=max_age_days)
    # 字段名与 VideoCacheStats 完全一致，供下方 get_video_cache_stats 直接展开
    # 还原；今后若 VideoCacheStats 增删字段，需要同步维护这里的字段映射。
    return {
        "file_count": stats.file_count,
        "total_size": stats.total_size,
        "oldest_mtime": stats.oldest_mtime,
        "newest_mtime": stats.newest_mtime,
    }


def get_video_cache_stats(max_age_days=None) -> cache_manager.VideoCacheStats:
    """在缓存边界之外把纯数据还原为 VideoCacheStats，调用方属性访问方式不变。"""

    # 还原时使用当前生效的 cache_manager 模块；即使模块被重新导入，也只是重建
    # 一个轻量 dataclass，不会再触发 pickle 的「类引用身份」校验。
    return cache_manager.VideoCacheStats(
        **get_video_cache_stats_data(max_age_days=max_age_days)
    )


def render_cache_management_settings(panel, *, tr):
    """渲染默认在线视频素材缓存的统计、预览和安全清理操作。"""
    with panel:
        cleanup_message = st.session_state.pop("video_cache_cleanup_message", None)
        if cleanup_message:
            message_type, message = cleanup_message
            if message_type == "success":
                st.success(message)
            else:
                st.warning(message)

        st.caption(tr("Video Cache Directory"))
        st.code(cache_manager.video_cache_dir(), language="text")

        total_stats = get_video_cache_stats()
        metric_count, metric_size, metric_oldest = st.columns(3)
        metric_count.metric(tr("Cache File Count"), total_stats.file_count)
        metric_size.metric(
            tr("Cache Total Size"), format_file_size(total_stats.total_size)
        )
        oldest_text = (
            datetime.fromtimestamp(total_stats.oldest_mtime).strftime("%Y-%m-%d")
            if total_stats.oldest_mtime is not None
            else "-"
        )
        metric_oldest.metric(tr("Oldest Cache Date"), oldest_text)

        st.caption(tr("Video Cache Management Help"))
        cleanup_options = (30, 7, 90, None)
        cleanup_labels = {
            30: tr("Cache Older Than 30 Days"),
            7: tr("Cache Older Than 7 Days"),
            90: tr("Cache Older Than 90 Days"),
            None: tr("All Video Cache"),
        }
        max_age_days = st.selectbox(
            tr("Cache Cleanup Range"),
            options=cleanup_options,
            format_func=lambda value: cleanup_labels[value],
            key="video_cache_cleanup_range",
        )
        cleanup_preview = get_video_cache_stats(max_age_days=max_age_days)
        st.info(
            tr("Cache Cleanup Preview").format(
                count=cleanup_preview.file_count,
                size=format_file_size(cleanup_preview.total_size),
            )
        )

        confirm_nonce = st.session_state.get("video_cache_cleanup_confirm_nonce", 0)
        confirmed = st.checkbox(
            tr("Confirm Cache Cleanup"),
            key=f"video_cache_cleanup_confirm_{confirm_nonce}",
        )
        refresh_col, open_col, cleanup_col = st.columns(3)
        if refresh_col.button(
            tr("Refresh Cache Stats"),
            key="refresh_video_cache_stats",
            use_container_width=True,
            icon=":material/refresh:",
        ):
            get_video_cache_stats_data.clear()
            st.rerun(scope="fragment")

        if open_col.button(
            tr("Open Cache Directory"),
            key="open_video_cache_directory",
            use_container_width=True,
            icon=":material/folder_open:",
        ):
            webbrowser.open(Path(cache_manager.video_cache_dir()).as_uri())

        cleanup_disabled = not confirmed or cleanup_preview.file_count == 0
        if cleanup_col.button(
            tr("Clean Cache Now"),
            key="clean_video_cache_now",
            type="primary",
            disabled=cleanup_disabled,
            use_container_width=True,
            icon=":material/delete_sweep:",
        ):
            result = cache_manager.clean_video_cache(max_age_days=max_age_days)
            message_key = (
                "Cache Cleanup Completed With Failures"
                if result.failed_count
                else "Cache Cleanup Completed"
            )
            st.session_state["video_cache_cleanup_message"] = (
                "warning" if result.failed_count else "success",
                tr(message_key).format(
                    count=result.deleted_count,
                    size=format_file_size(result.deleted_size),
                    failed=result.failed_count,
                ),
            )
            # Streamlit 不允许在控件实例化后修改同名 session_state。通过递增
            # nonce 让下一次 fragment rerun 创建未勾选的新控件，避免清理完成后
            # 危险确认状态被继续保留。
            st.session_state["video_cache_cleanup_confirm_nonce"] = confirm_nonce + 1
            get_video_cache_stats_data.clear()
            st.rerun(scope="fragment")


def render_logging_settings(*, tr):
    level, log_requests = get_logging_options()
    with st.expander(tr("Diagnostic Logging")):
        st.caption(tr("Diagnostic Logging Help"))
        with st.form("diagnostic_logging_form"):
            selected_level = st.selectbox(
                tr("Log Level"),
                LOG_LEVELS,
                index=LOG_LEVELS.index(level),
                key="diagnostic_log_level",
            )
            selected_trace = st.checkbox(
                tr("Trace API Requests"),
                value=log_requests,
                key="diagnostic_log_requests",
                help=tr("Trace API Requests Help"),
            )
            apply = st.form_submit_button(tr("Apply Logging Settings"))
        if apply:
            # 诊断不改变生成参数，直接生效；持久化仍走非阻塞配置队列。
            config.update_logging_options(selected_level, selected_trace)
            _save_runtime_config()
            st.success(tr("Logging Settings Applied"))


def open_desktop_storage_folder(path: Path, *, tr):
    try:
        desktop_storage.open_directory(path)
    except OSError:
        st.error(tr("Storage Folder Open Failed"))


def choose_desktop_storage_folder(current: Path):
    try:
        selected = desktop_storage.pick_directory(current)
        if selected:
            st.session_state["desktop_storage_folder"] = selected
    except (OSError, UnicodeError):
        st.session_state["desktop_storage_picker_failed"] = True


def render_desktop_storage_settings(*, tr):
    current = paths.storage_root()
    configured = desktop_storage.configured_directory()
    saved = str(configured or current)
    busy = webui_task.has_active_generations()
    invalid = False
    with st.container(horizontal=True, vertical_alignment="bottom", gap="small"):
        path = st.text_input(
            tr("Storage Folder"), value=saved, key="desktop_storage_folder", disabled=busy,
        )
        if desktop_storage.can_pick_directory():
            st.button(
                tr("Choose Storage Folder"), key="choose_desktop_storage", disabled=busy,
                on_click=choose_desktop_storage_folder, args=(current,),
            )
        if st.button(tr("Open Storage Folder Short"), key="open_desktop_storage_settings"):
            open_desktop_storage_folder(current, tr=tr)
        if path.strip() != saved and st.button(
            tr("Save Storage Folder"), key="save_desktop_storage", disabled=busy
        ):
            try:
                configured = desktop_storage.save_directory(path)
            except (OSError, ValueError):
                invalid = True
            else:
                st.rerun()
    if invalid:
        st.error(tr("Storage Folder Invalid"))
    if st.session_state.pop("desktop_storage_picker_failed", False):
        st.error(tr("Storage Folder Open Failed"))
    if busy:
        st.caption(tr("Storage Folder Busy"))
    if configured and configured != current:
        st.caption(tr("Storage Folder Restart"))


def render_interface_settings(left_config_panel, ui_settings, *, is_desktop, tr):
    with left_config_panel:
        if left_config_panel.open:
            if is_desktop:
                render_desktop_storage_settings(tr=tr)
                st.divider()
            hide_log = st.checkbox(
                tr("Hide Log"),
                value=ui_settings.get("hide_log", False),
                key="hide_log_checkbox",
                on_change=save_setting_from_widget,
                args=("ui", "hide_log", "hide_log_checkbox", lambda value: value),
            )
            _set_runtime_config("ui", "hide_log", hide_log)
            render_logging_settings(tr=tr)
