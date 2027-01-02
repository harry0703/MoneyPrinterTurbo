import html
import os
import sys
from pathlib import Path

import streamlit as st
from loguru import logger
from streamlit_tour import Step, Tour

# WebUI 作为独立入口运行时，需要让项目根目录优先于第三方依赖，
# 避免依赖中的同名 app 包遮蔽 MoneyPrinterTurbo 自己的 app 包。
root_dir = os.path.dirname(os.path.dirname(os.path.realpath(__file__)))
if root_dir in sys.path:
    sys.path.remove(root_dir)
sys.path.insert(0, root_dir)

from app.config import config
from app.models.llm_provider import (
    DEFAULT_LLM_PROVIDER_ID,
    LLM_PROVIDER_REGISTRY,
)
from app.models.schema import (
    VideoParams,
)
from app.services import (
    llm,
)
from app.services import task as tm
from app.services import version_checker
from app.providers.tts import voxcpm
from app.utils.logging_utils import (
    configure_terminal_logger,
    get_logging_options,
)
from app.utils import utils
from webui.components.grouped_select import grouped_selectbox
from webui.core.settings import (
    _save_runtime_config, _saved_ui_choice, _set_runtime_config,
)
from webui.core.session import initialize_creation_session, session_translators
from webui.core.widgets import (
    localized_widget_key, stable_selectbox,
)
from webui.features.subtitle.panel import render_subtitle_settings
from webui.features.generation.controls import render_generation_controls
from webui.features.generation.run_view import current_generation_task_id, generation_is_busy
from webui.features.material.panel import render_video_settings
from webui.features.material.video_providers import render_estimated_material_charge
from webui.features.script.loomloom_panel import render_loomloom_script_generation
from webui.features.audio import VOICE_MODE_TTS
from webui.features.audio.panel import render_audio_settings
from webui.features.tasks.panel import render_task_manager_entry
from webui.features.tasks.restore_state import apply_pending_settings_preset, apply_pending_task_restore
from webui.features.tasks.restore_panel import (
    dismiss_task_restore_dialog,
    render_task_restore_confirmation,
)
from webui.features.script.panel import (
    effective_script_generation_backend,
    render_local_script_generation,
    reset_script_system_prompt,
    script_generation_method_help,
)
from webui.settings.dialog import render_settings_dialog
from webui.settings.navigation import (
    current_material_provider_labels, dismiss_settings_dialog, llm_provider_readiness,
    material_provider_readiness, open_material_settings_dialog, open_settings_dialog,
    open_tts_settings_dialog, sync_provider_widgets,
)
from webui.settings.llm import (
    get_llm_provider_label,
)

st.set_page_config(
    page_title="MoneyPrinterTurbo",
    page_icon="🤖",
    layout="wide",
    initial_sidebar_state="auto",
    menu_items={
        "Report a bug": "https://github.com/harry0703/MoneyPrinterTurbo/issues",
        "About": "# MoneyPrinterTurbo\nSimply provide a topic or keyword for a video, and it will "
        "automatically generate the video copy, video materials, video subtitles, "
        "and video background music before synthesizing a high-definition short "
        "video.\n\nhttps://github.com/harry0703/MoneyPrinterTurbo",
    },
)


# Streamlit 1.59 会在页面右上角默认展示 Deploy、skills nudge 等平台入口。
# MoneyPrinterTurbo 是面向终端用户的本地工具，这些入口会造成顶部大块空白，
# 也会让新用户误以为需要安装额外组件。这里统一隐藏 Streamlit 平台工具栏，
# 并压缩主容器顶部留白，只保留项目自己的标题、语言选择和业务设置区域。
style_file = Path(__file__).with_name("styles.css")
streamlit_style = style_file.read_text(encoding="utf-8")
is_desktop = os.environ.get("MPT_DESKTOP") == "1"
if is_desktop:
    desktop_style = style_file.with_name("desktop.css")
    streamlit_style += "\n" + desktop_style.read_text(encoding="utf-8")
st.markdown(f"<style>{streamlit_style}</style>", unsafe_allow_html=True)
# 定义资源目录
font_dir = utils.font_dir()
i18n_dir = os.path.join(root_dir, "webui", "i18n")
config_file = os.path.join(root_dir, "webui", ".streamlit", "webui.toml")
# 语言列表必须在会话状态初始化前可用，首次访问时才能把浏览器 locale 映射到
# 项目真正支持的语言；自动识别结果只进入当前会话，不修改全局配置。
locales = utils.load_locales(i18n_dir)
DEFAULT_VOXCPM_VOICE = voxcpm.VOXCPM_DEFAULT_VOICE
ONBOARDING_TOUR_KEY = "mpt-onboarding-v1"
ONBOARDING_OFFSET_KEY = f"{ONBOARDING_TOUR_KEY}-offset"
# -----------------------------------------------------------------------------
# 启动配置、会话状态与本地化
# -----------------------------------------------------------------------------


def _run_llm_read_operation(operation_name, operation):
    """
    使用稳定的当前 LLM 配置执行只读请求，并避免等待视频生成任务。

    能立即取得配置锁时继续沿用原来的互斥保护；锁已被后台视频任务持有时，
    全局配置在任务结束前不会发生变化，因此可以安全复制当前配置，并叠加页面
    尚未落盘的 Provider、模型和密钥。这样新文案使用界面中的最新选择，同时
    不会改变正在生成的视频任务。
    """
    with config.try_runtime_config_lock() as lock_acquired:
        # 配置层在复制全局值和叠加待更新值期间持有队列锁，因此快照只能看到
        # 更新前或更新后的完整状态，不会混用两组 Provider 参数。
        app_config_snapshot = config.snapshot_config_with_pending(config.app)
        if lock_acquired:
            return operation(app_config_snapshot)

    logger.info(
        f"run read-only LLM operation with active task configuration: "
        f"operation={operation_name}"
    )
    return operation(app_config_snapshot)


initialize_creation_session(locales, recover_cross_posts=tm.recover_interrupted_cross_posts)


tr, tr_optional = session_translators(locales)


# -----------------------------------------------------------------------------
# 任务管理：历史扫描、运行状态、参数恢复与列表交互
# -----------------------------------------------------------------------------


@st.dialog(
    tr("Regenerate Task"),
    width="small",
    on_dismiss=dismiss_task_restore_dialog,
)
def _render_task_restore_dialog(task_id):
    render_task_restore_confirmation(task_id, tr=tr)


def _render_brand(available_update: str | None = None):
    """渲染项目名称、当前版本和可选的更新入口。"""
    update_link = ""
    if available_update:
        update_label = html.escape(
            tr("Update Available").format(version=available_update)
        )
        # Streamlit 会继续用 Markdown 解析传入的 HTML。这里保持链接为单行，
        # 避免多行字符串的缩进被识别成代码块，导致页面直接显示 HTML 源码。
        update_link = (
            '<a class="mpt-brand__update" '
            f'href="{version_checker.LATEST_RELEASE_PAGE_URL}" '
            'target="_blank" rel="noopener noreferrer" '
            f'aria-label="{update_label}" title="{update_label}">'
            f"{update_label}</a>"
        )
    st.markdown(
        f"""
        <h1 class="mpt-brand">
            <span class="mpt-brand__name">MoneyPrinterTurbo</span>
            <a class="mpt-brand__version"
               href="https://github.com/harry0703/MoneyPrinterTurbo"
               target="_blank"
               rel="noopener noreferrer"
               aria-label="Open MoneyPrinterTurbo on GitHub"
               title="Open project on GitHub">v{html.escape(str(config.project_version))}</a>
            {update_link}
        </h1>
        """,
        unsafe_allow_html=True,
    )


def _onboarding_identity():
    offset = st.session_state.get(ONBOARDING_OFFSET_KEY, 0)
    key = f"{ONBOARDING_TOUR_KEY}-{offset}" if offset else ONBOARDING_TOUR_KEY
    return offset, key, f"{Tour.STATE_PREFIX}-{key}-active"


def _open_provider_settings_from_creation(next_step, open_dialog):
    _, _, active_key = _onboarding_identity()
    if st.session_state.get(active_key, False):
        st.session_state[active_key] = False
        st.session_state[ONBOARDING_OFFSET_KEY] = next_step
    open_dialog()


def _open_voiceover_settings_from_creation(provider=None):
    # The music shortcut targets a provider explicitly; only the voiceover
    # selector is an onboarding step.
    if provider is not None:
        open_tts_settings_dialog(provider)
    else:
        _open_provider_settings_from_creation(3, open_tts_settings_dialog)


@st.fragment(run_every="1s")
def _render_pending_version_check():
    """检查未完成时只刷新品牌区域，避免阻塞或反复执行整页表单。"""
    snapshot = version_checker.poll_available_update(config.project_version)
    if snapshot.complete:
        # 检查完成后刷新一次整页，让顶部栏改为静态渲染并停止 fragment 轮询。
        # 该刷新发生在后台请求完成之后，不会延迟初始页面的其它内容。
        _, key, active_key = _onboarding_identity()
        if st.session_state.get(f"{key}-auto-started") and not st.session_state.get(active_key):
            st.rerun(scope="app")
        # Rebuilding the highlighted button during the first-run tour can
        # leave Driver.js attached to a stale DOM element. Update the version
        # link in place until the tour finishes and the next full run stops polling.
        _render_brand(snapshot.available_version)
    else:
        _render_brand()


def _render_top_bar():
    """渲染品牌、任务管理、设置和语言切换组成的页面顶部栏。"""
    # 顶部栏分为品牌区和操作区两个独立区域。窄屏下由 Streamlit
    # 将两个区域整体换行，操作区内部再根据剩余宽度自动换行。
    with st.container(key="top_bar"):
        brand_col, actions_col = st.columns(
            [3.5, 2.0],
            vertical_alignment="center",
            gap="small",
        )

    with brand_col:
        update_snapshot = version_checker.poll_available_update(config.project_version)
        if update_snapshot.complete:
            _render_brand(update_snapshot.available_version)
        else:
            _render_pending_version_check()

    with actions_col:
        with st.container(
            key="top_bar_actions",
            horizontal=True,
            horizontal_alignment="right",
            vertical_alignment="center",
            gap="small",
            width="stretch",
        ):
            render_task_manager_entry(tr=tr, is_desktop=is_desktop)

            st.button(
                tr("Settings"),
                key="open_settings_dialog_button",
                type="secondary",
                icon=":material/settings:",
                width="content",
                on_click=open_settings_dialog,
            )

            language_codes = list(locales.keys())
            selected_index = 0
            for i, code in enumerate(language_codes):
                if code == st.session_state.get("ui_language", ""):
                    selected_index = i

            selected_language_code = st.selectbox(
                "Language / 语言",
                options=language_codes,
                index=selected_index,
                format_func=lambda code: locales[code].get("Language", code),
                key="top_language_code_selector",
                label_visibility="collapsed",
                width=180,
            )
            if selected_language_code:
                previous_language = st.session_state.get("ui_language", "")
                if selected_language_code != previous_language:
                    logger.info(
                        "UI language changed by user: "
                        f"previous_language={previous_language or '<empty>'}, "
                        f"selected_language={selected_language_code}"
                    )
                    st.session_state["ui_language"] = selected_language_code
                    # 浏览器自动识别只影响当前会话；只有用户主动切换下拉框时才
                    # 写入 config.toml，后续新会话将优先使用该明确选择。
                    _set_runtime_config("ui", "language", selected_language_code)
                    _save_runtime_config()
                    # 切换语言会先重跑顶部栏，正文控件尚未渲染就触发 rerun。
                    # 显式保留本次创作内容，防止 Streamlit 清理旧控件状态后，
                    # 新语言页面把已经输入的主题、文案和关键词重置为空。
                    for content_key in ("video_subject", "video_script", "video_terms"):
                        if content_key in st.session_state:
                            st.session_state[content_key] = st.session_state[content_key]
                    # 切换语言后强制刷新，避免 selectbox 继续展示旧语言文案。
                    st.rerun()


support_locales = [
    "ca-ES",
    "zh-CN",
    "zh-HK",
    "zh-TW",
    "de-DE",
    "en-US",
    "es-ES",
    "fr-FR",
    "id-ID",
    "it-IT",
    "ru-RU",
    "uk-UA",
    "vi-VN",
    "th-TH",
    "tr-TR",
]


# -----------------------------------------------------------------------------
# 通用 UI 组件、资源缓存与日志
# -----------------------------------------------------------------------------


@st.cache_resource
def init_log():
    # 基础日志 Handler 属于进程级资源，而不是页面会话状态。Streamlit 每次组件
    # 交互都会 rerun 页面脚本，代码热重载也可能让缓存失效。日志初始化只能
    # 精确替换终端 Handler，不能清空正在生成任务使用的 WebUI 临时 Handler。
    _lvl = get_logging_options()[0]

    return configure_terminal_logger(
        sys.stdout,
        level=_lvl,
        colorize=True,
    )


init_log()


# Tour navigation emits component state; keep reruns local so Driver.js
# does not lose the highlighted Streamlit element mid-tour.
@st.fragment
def render_onboarding_tour(voice_mode):
    offset, key, active_key = _onboarding_identity()
    if st.session_state.get("settings_dialog_open", False):
        if offset:
            # The base one-time tour was left through a configuration link.
            # Its remaining steps resume in this session after the dialog closes.
            st.html(
                "<script>try { localStorage.setItem("
                f"'{Tour.STATE_PREFIX}{ONBOARDING_TOUR_KEY}', '1');"
                " } catch {} </script>",
                unsafe_allow_javascript=True,
            )
        return

    def provider_button(widget):
        key = localized_widget_key(widget)
        return f".st-key-{key}_component .mpt-grouped-select__settings"

    audio_selector = (
        provider_button("tts_server_select")
        if voice_mode == VOICE_MODE_TTS
        else f".st-key-{localized_widget_key('voice_mode_control')}"
    )
    targets = (
        ("Model Settings", provider_button("main_llm_provider_select")),
        ("Video Provider", provider_button("video_source_select")),
        ("Audio Provider", audio_selector),
        ("Generate Video", ".st-key-generate_video_button"),
    )
    steps = [
        Step(selector, {
            "title": tr(f"Onboarding {section} Title"),
            "description": tr(f"Onboarding {section} Description"),
            "side": "top" if section == "Generate Video" else "bottom",
            "align": "center",
        })
        for section, selector in targets[offset:]
    ]

    # streamlit-tour 1.1.0 没有在 Python 构造参数中暴露导航文案，但底层
    # Driver.js 支持在每一步的 popover 配置中覆盖按钮文本。这里统一注入本地化
    # 文案，并对内容做 HTML 转义，因为组件会通过 innerHTML 渲染这些字段。
    previous_text = html.escape(tr("Onboarding Previous"))
    next_text = html.escape(tr("Onboarding Next"))
    done_text = html.escape(tr("Onboarding Done"))
    for index, step in enumerate(steps):
        step.popover["prevBtnText"] = f"&larr; {previous_text}"
        # Driver.js 会在合并单步配置时覆盖已经替换过变量的进度模板，因此直接
        # 写入当前步骤和总步骤数，避免页面显示未解析的 {{current}} 占位符。
        step.popover["progressText"] = f"{offset + index + 1} / {len(targets)}"
        if index == len(steps) - 1:
            step.popover["doneBtnText"] = done_text
        else:
            step.popover["nextBtnText"] = f"{next_text} &rarr;"

    auto_start_key = f"{key}-auto-started"
    if not st.session_state.get(auto_start_key, False):
        # Provider buttons are rendered by a client component. A Python
        # rerun can finish before the button exists in the browser.
        wait_for_target = st.components.v2.component(
            "mpt_onboarding_target_ready",
            js="""
                export default function ({data, setStateValue}) {
                    const observer = new MutationObserver(check);
                    function check() {
                        const target = document.querySelector(data.selector);
                        if (!target || target.hidden || !target.getClientRects().length) return;
                        observer.disconnect();
                        setStateValue("ready", true);
                    }
                    observer.observe(document.body, {
                        subtree: true, childList: true, attributes: true,
                        attributeFilter: ["hidden"]
                    });
                    check();
                    return () => observer.disconnect();
                }
            """,
        )
        state = wait_for_target(
            key=f"{key}-target", data={"selector": steps[0].element}, height=0,
            default={"ready": False}, on_ready_change=lambda: None,
        )
        if not state.ready:
            return
        st.session_state[auto_start_key] = True
        st.session_state[active_key] = True

    tour = Tour(
        steps=steps,
        key=key,
        show_progress=True,
        animate=True,
        overlay_opacity=0.55,
        one_time_tour=not offset,
    )

    # 每个 Streamlit 会话只主动启动一次。是否已经完成则由组件通过浏览器
    # localStorage 判断，避免页面 rerun 或普通控件交互反复弹出引导。
    if tour.result and tour.result.skipped:
        # streamlit-tour reports an already-completed tour as skipped without
        # clearing its active flag, so it should no longer defer the brand rerun.
        st.session_state[active_key] = False


@st.dialog(tr("Final Prompt Preview"), width="large")
def render_script_prompt_preview(prompt):
    """展示将要发送给大模型的完整脚本生成提示词。"""
    st.code(prompt, language="markdown", wrap_lines=True)


# -----------------------------------------------------------------------------
# 设置预设导出导入与密钥备份
# -----------------------------------------------------------------------------


# -----------------------------------------------------------------------------
# 设置与提示词弹窗
# -----------------------------------------------------------------------------


# 设置属于低频操作，使用中等尺寸 Dialog 避免长期占用主页面纵向空间，
# 同时控制阅读行宽，避免弹窗在宽屏设备上显得过于松散。
# Dialog 继承 fragment 行为，内部控件交互只重绘弹窗；函数末尾单独保存配置，
# 关闭时通过回调触发整页同步，确保生成流程读取最新 Provider 和界面设置。
# Provider browsing is independent of the provider used for generation.
@st.dialog(
    tr("Settings"),
    width="large",
    on_dismiss=dismiss_settings_dialog,
)
def _render_settings_dialog():
    render_settings_dialog(tr=tr, tr_optional=tr_optional, locales=locales, is_desktop=is_desktop)


# -----------------------------------------------------------------------------
# 主生成表单：文案、视频、音频与字幕面板
# -----------------------------------------------------------------------------


def _render_main_llm_selector():
    from webui.settings.provider_manager import (
        include_unavailable_provider,
        llm_selector_sections,
        provider_option_statuses,
    )

    settings = config.snapshot_config_with_pending(config.app)
    labels = {
        provider.provider_id: get_llm_provider_label(provider, tr_optional=tr_optional)
        for provider in LLM_PROVIDER_REGISTRY
    }
    saved_provider = str(settings.get("llm_provider") or DEFAULT_LLM_PROVIDER_ID).lower()
    configured = llm_provider_readiness(settings)
    statuses, notes = provider_option_statuses(
        labels, configured, tr("Provider Configured"), tr("Provider Configure First"),
    )
    descriptions = {
        provider.provider_id: provider.resolve_model_name(
            settings.get(provider.config_key("model_name"), ""),
            settings.get(provider.config_key("base_url"), ""),
        )
        for provider in LLM_PROVIDER_REGISTRY
        if provider.provider_id in configured or provider.provider_id in {
            saved_provider, st.session_state.get(localized_widget_key("main_llm_provider_select"))
        }
    }
    groups = [(tr(group), ids) for group, ids in llm_selector_sections(labels)]
    include_unavailable_provider(groups, labels, notes, saved_provider, tr)
    selected = grouped_selectbox(
        tr("Main LLM Label"),
        groups=groups,
        default_value=saved_provider,
        key=localized_widget_key("main_llm_provider_select"),
        format_func=labels.__getitem__,
        option_statuses=statuses,
        option_descriptions=descriptions,
        selection_notes=notes,
        settings_label=tr("Configure Material Sources"),
        on_settings=lambda: _open_provider_settings_from_creation(
            1, lambda: open_settings_dialog("llm")
        ),
    )
    if selected != saved_provider:
        _set_runtime_config("app", "llm_provider", selected)
        sync_provider_widgets("main_llm_provider_select", selected)

    backend = st.session_state.get(
        localized_widget_key("script_generation_backend_select"),
        effective_script_generation_backend(),
    )
    if backend == "loomloom":
        st.caption(tr("LLM Batch Backend Notice"))


def _render_script_settings(panel, params):
    """渲染文案设置并更新生成参数。"""
    with panel:
        with st.container(border=True):
            st.write(tr("Video Script Settings"))
            _render_main_llm_selector()
            params.video_subject = st.text_area(
                tr("Video Subject"),
                help=tr("Video Subject Help"),
                placeholder=tr("Video Subject Placeholder"),
                height=96,
                key="video_subject",
            ).strip()

            video_languages = [
                (tr("Auto Detect"), ""),
            ]
            for code in support_locales:
                video_languages.append((code, code))

            selected_language_code = stable_selectbox(
                tr("Script Language"),
                options=[value for _, value in video_languages],
                default_value=_saved_ui_choice(
                    "video_language",
                    [value for _, value in video_languages],
                    "",
                ),
                key="script_language_select",
                format_func=lambda value: dict(
                    (v, label) for label, v in video_languages
                )[value],
            )
            params.video_language = selected_language_code
            _set_runtime_config("ui", "video_language", params.video_language)

            # 使用带 key 的局部容器限定折叠入口样式，保持 expander 的原生交互，
            # 同时避免样式误伤页面顶部的“基础设置”等其他折叠区域。
            with st.container(key="advanced_settings_script"):
                with st.expander(tr("Advanced Script Settings"), expanded=False):
                    script_backend_options = ["local", "loomloom"]
                    script_backend_labels = {
                        "local": tr("Local LLM Script Generation"),
                        "loomloom": tr("Shengsuan Cloud Batch Script Generation"),
                    }
                    script_backend_widget_key = localized_widget_key(
                        "script_generation_backend_select"
                    )
                    current_script_backend = st.session_state.get(
                        script_backend_widget_key,
                        effective_script_generation_backend(),
                    )
                    script_generation_backend = stable_selectbox(
                        tr("Script Generation Method"),
                        options=script_backend_options,
                        default_value=effective_script_generation_backend(),
                        key="script_generation_backend_select",
                        format_func=lambda value: script_backend_labels[value],
                        help=script_generation_method_help(current_script_backend, tr=tr),
                    )
                    _set_runtime_config(
                        "app", "script_generation_backend", script_generation_backend
                    )

                    params.paragraph_number = st.slider(
                        tr("Script Paragraph Number"),
                        min_value=llm.MIN_SCRIPT_PARAGRAPH_NUMBER,
                        max_value=llm.MAX_SCRIPT_PARAGRAPH_NUMBER,
                        key="paragraph_number_input",
                    )
                    _set_runtime_config(
                        "ui", "paragraph_number", params.paragraph_number
                    )
                    params.video_script_prompt = st.text_area(
                        tr("Custom Script Requirements"),
                        height=100,
                        max_chars=llm.MAX_SCRIPT_PROMPT_LENGTH,
                        placeholder=tr("Custom Script Requirements Placeholder"),
                        key="video_script_prompt",
                    ).strip()
                    _set_runtime_config(
                        "ui", "video_script_prompt", params.video_script_prompt
                    )

                    system_prompt = st.text_area(
                        tr("Custom System Prompt"),
                        height=240,
                        max_chars=llm.MAX_SCRIPT_SYSTEM_PROMPT_LENGTH,
                        key="custom_system_prompt",
                    ).strip()
                    # 默认内容由服务层统一维护。界面虽然直接展示默认提示词，但只有
                    # 用户实际修改后才随任务传递，避免历史任务固化旧版本默认规则。
                    params.custom_system_prompt = (
                        ""
                        if system_prompt == llm.DEFAULT_SCRIPT_SYSTEM_PROMPT.strip()
                        else system_prompt
                    )
                    _set_runtime_config(
                        "ui", "custom_system_prompt", params.custom_system_prompt
                    )

                    restore_prompt_col, preview_prompt_col = st.columns(2)
                    if restore_prompt_col.button(
                        tr("Restore Default System Prompt"),
                        key="restore_default_system_prompt",
                        icon=":material/restart_alt:",
                        on_click=reset_script_system_prompt,
                        use_container_width=True,
                    ):
                        st.toast(tr("Default System Prompt Restored"))
                    if preview_prompt_col.button(
                        tr("Preview Final Prompt"),
                        key="preview_final_script_prompt",
                        icon=":material/preview:",
                        use_container_width=True,
                    ):
                        render_script_prompt_preview(
                            llm.build_script_prompt(
                                video_subject=params.video_subject,
                                language=params.video_language,
                                paragraph_number=params.paragraph_number,
                                video_script_prompt=params.video_script_prompt,
                                custom_system_prompt=params.custom_system_prompt,
                            )
                        )

            # 模型发现只增强视频素材，不改变用户明确选择的文案 Provider。
            if effective_script_generation_backend() == "loomloom":
                render_loomloom_script_generation(params, tr=tr)
            else:
                render_local_script_generation(
                    params, tr=tr, run_llm_read_operation=_run_llm_read_operation
                )
            params.video_script = st.text_area(
                tr("Video Script"),
                help=tr("Video Script Help"),
                height=180,
                key="video_script",
            )
            video_source = st.session_state.get(
                localized_widget_key("video_source_select"),
                config.snapshot_config_with_pending(config.app).get("video_source"),
            )
            is_aigei = video_source == "aigei"
            regenerate_chinese = (
                st.session_state.pop("aigei_keywords_pending", False) and is_aigei
            )
            generate_keywords = False
            if effective_script_generation_backend() == "loomloom":
                st.caption(tr("LoomLoom Video Terms Reuse Help"))
            else:
                generate_keywords = st.button(
                    tr("Generate Video Keywords"),
                    key="auto_generate_terms",
                    use_container_width=True,
                    type="secondary",
                    icon=":material/auto_awesome:",
                )
            if generate_keywords or regenerate_chinese:
                if not utils.remove_pause_tags(params.video_script):
                    # 仅有停顿标签时也没有可供提取关键词的文案。
                    st.toast(tr("Please Enter the Video Subject"))
                    st.warning(tr("Please Enter the Video Subject"))
                else:
                    with st.spinner(tr("Generating Video Keywords")):
                        terms = _run_llm_read_operation(
                            "generate_terms",
                            lambda app_config_snapshot: llm.generate_terms(
                                params.video_subject,
                                params.video_script,
                                amount=8 if params.match_materials_to_script else 5,
                                match_script_order=params.match_materials_to_script,
                                app_config=app_config_snapshot,
                                keyword_language="zh" if regenerate_chinese else "en",
                                split_commas=True,
                            ),
                        )
                        if not terms:
                            st.error(tr("Video Keywords Generation Failed"))
                        else:
                            st.session_state["video_terms"] = ", ".join(terms)

            params.video_terms = st.text_area(
                tr("Aigei Video Keywords" if is_aigei else "Video Keywords"),
                help=tr("Aigei Video Keywords Help" if is_aigei else "Video Keywords Help"),
                key="video_terms",
            )


def _render_application():
    """按固定顺序渲染顶部栏、弹窗、生成表单和任务结果。"""
    _render_top_bar()

    if st.session_state.get("settings_dialog_open", False):
        _render_settings_dialog()

    if apply_pending_settings_preset(tr=tr):
        st.success(tr("Settings Preset Imported"))

    restore_applied = apply_pending_task_restore(tr=tr)
    restore_candidate_id = st.session_state.get("task_restore_candidate_id")
    if restore_candidate_id:
        _render_task_restore_dialog(restore_candidate_id)
    restore_succeeded = st.session_state.pop("task_restore_succeeded", False)
    # The notice keeps its place after it is gone. If the form moved up instead,
    # the browser would rebuild it and drop files that are still uploading.
    restore_notice = st.empty()
    if restore_applied or restore_succeeded:
        restore_notice.success(tr("Task Configuration Loaded"))

    with st.container(key="main_settings_grid"):
        panel = st.columns(4)
    left_panel = panel[0]
    middle_panel = panel[1]
    audio_panel = panel[2]
    right_panel = panel[3]

    params = VideoParams(video_subject="")
    params.match_materials_to_script = bool(
        st.session_state.get("match_materials_to_script", False)
    )
    _render_script_settings(left_panel, params)

    uploaded_files, charge_panel = render_video_settings(
        middle_panel, params, tr=tr,
        provider_labels=lambda settings: current_material_provider_labels(tr_optional=tr_optional, settings=settings),
        provider_readiness=material_provider_readiness,
        open_material_settings=lambda: _open_provider_settings_from_creation(
            2, open_material_settings_dialog
        ),
        generation_is_busy=lambda: generation_is_busy(current_generation_task_id()),
    )
    uploaded_audio_file, uploaded_bgm_file, voice_mode = render_audio_settings(
        audio_panel, params, tr=tr, locales=locales,
        open_tts_settings=_open_voiceover_settings_from_creation,
        sync_provider_widgets=sync_provider_widgets,
    )
    if charge_panel is not None:
        with charge_panel:
            render_estimated_material_charge(params, voice_mode, uploaded_audio_file, tr=tr)

    render_subtitle_settings(right_panel, params, tr=tr, font_dir=font_dir)

    generation_submitted = render_generation_controls(
        params,
        uploaded_files,
        uploaded_audio_file,
        uploaded_bgm_file,
        voice_mode, tr=tr, render_onboarding_tour=lambda: render_onboarding_tour(voice_mode),
        provider_labels=lambda: current_material_provider_labels(tr_optional=tr_optional),
    )

    # 生成分支在启动后台线程前已经请求过保存。普通控件交互继续请求非阻塞保存；
    # 如果后台任务正在使用配置，配置层会在任务结束时自动应用并落盘最新值。
    if not generation_submitted:
        _save_runtime_config()


_render_application()
if is_desktop:
    # 纯样式通过 Streamlit 的事件容器发送，不额外占用页面空间。
    st.html('<style id="mpt-desktop-ready"></style>')
