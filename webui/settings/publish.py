"""The Auto-Publish settings area and setup links."""

import streamlit as st

from webui.core.settings import _set_runtime_config
from webui.core.widgets import save_setting_from_widget

# Upload-Post 的 API Key 与发布用户分别在两个页面管理，并且发布用户名称
# 不等于登录邮箱。集中维护入口可以避免多语言文案各自硬编码 URL 后发生偏差，
# 也方便用户从 WebUI 直接完成首次配置和后续账号维护。
UPLOAD_POST_API_KEYS_URL = "https://app.upload-post.com/api-keys"
UPLOAD_POST_MANAGE_USERS_URL = "https://app.upload-post.com/manage-users"


def render_upload_post_settings(app_settings, *, tr):
    st.caption(tr("Automatically publish generated videos to social media using upload-post.com"))
    title = tr("Provider Setup Guide")
    guide = tr("Upload-Post Setup Guide").format(
        api_keys_url=UPLOAD_POST_API_KEYS_URL,
        manage_users_url=UPLOAD_POST_MANAGE_USERS_URL,
    )

    with st.container(key="upload_post_settings"):
        form, guide_column = st.columns([2, 1], gap="medium")
        with guide_column:
            with st.container(key="upload_post_guide_desktop", border=True, gap="small"):
                st.markdown(f"**{title}**")
                st.markdown(guide)
        with form:
            with st.container(key="upload_post_guide_mobile"):
                with st.expander(title):
                    st.markdown(guide)

            is_enabled = app_settings.get("upload_post_enabled", False)
            is_auto = app_settings.get("upload_post_auto_upload", False)

            # 两个键各自独立:enabled 允许外部流程调用 Upload-Post,
            # auto_upload 才决定渲染完成后是否自动发布。合并成一个复选框会在
            # 两键不一致的配置下,仅打开设置对话框就把 enabled 改写为 False。
            upload_post_enabled = st.checkbox(
                tr("Enable Upload-Post Integration"),
                value=is_enabled,
                key="upload_post_enabled_checkbox",
                on_change=save_setting_from_widget,
                args=(
                    "app",
                    "upload_post_enabled",
                    "upload_post_enabled_checkbox",
                    lambda value: value,
                ),
            )
            if upload_post_enabled != is_enabled:
                _set_runtime_config(
                    "app", "upload_post_enabled", upload_post_enabled
                )

            upload_post_api_key = st.text_input(
                tr("Upload-Post API Key"),
                value=app_settings.get("upload_post_api_key", ""),
                type="password",
                help=tr("Upload-Post API Key Help").format(
                    api_keys_url=UPLOAD_POST_API_KEYS_URL
                ),
                key="upload_post_api_key_input",
                on_change=save_setting_from_widget,
                args=(
                    "app",
                    "upload_post_api_key",
                    "upload_post_api_key_input",
                    lambda value: value,
                ),
            )
            if upload_post_api_key != app_settings.get("upload_post_api_key", ""):
                _set_runtime_config(
                    "app", "upload_post_api_key", upload_post_api_key
                )

            upload_post_username = st.text_input(
                tr("Upload-Post Profile Username"),
                value=app_settings.get("upload_post_username", ""),
                key="upload_post_username_input",
                on_change=save_setting_from_widget,
                args=(
                    "app",
                    "upload_post_username",
                    "upload_post_username_input",
                    lambda value: value,
                ),
            )
            if upload_post_username != app_settings.get("upload_post_username", ""):
                _set_runtime_config(
                    "app", "upload_post_username", upload_post_username
                )

            st.caption(tr("Upload-Post Profile Username Help").format(
                manage_users_url=UPLOAD_POST_MANAGE_USERS_URL
            ))

            saved_platforms = app_settings.get(
                "upload_post_platforms", ["tiktok", "instagram"]
            )
            # 发布流程还接受 facebook、youtube_shorts 等名称；把配置中已有的平台加入
            # 选项，否则 Streamlit 会因默认值不在选项中而报错。
            # 旧配置也可能只写了一个字符串，不能把它拆成单个字母。
            saved_names = (
                [saved_platforms]
                if isinstance(saved_platforms, str)
                else saved_platforms
            )
            platform_options = list(
                dict.fromkeys(["tiktok", "instagram", "youtube", *saved_names])
            )
            upload_post_platforms = st.multiselect(
                tr("Platforms"),
                options=platform_options,
                default=saved_platforms,
                key="upload_post_platforms_multiselect",
                on_change=save_setting_from_widget,
                args=(
                    "app",
                    "upload_post_platforms",
                    "upload_post_platforms_multiselect",
                    lambda value: value,
                ),
            )
            if upload_post_platforms != saved_platforms:
                _set_runtime_config(
                    "app", "upload_post_platforms", upload_post_platforms
                )

            # 与发布流程的判断保持一致。
            if any(name.startswith("youtube") for name in upload_post_platforms):
                yt_status_options = ["public", "private", "unlisted"]
                yt_saved = app_settings.get(
                    "upload_post_youtube_privacy_status", "public"
                )
                if yt_saved not in yt_status_options:
                    yt_saved = "public"
                upload_post_youtube_privacy_status = st.selectbox(
                    tr("YouTube Privacy Status"),
                    options=yt_status_options,
                    index=yt_status_options.index(yt_saved),
                    key="upload_post_youtube_privacy_status_selectbox",
                    on_change=save_setting_from_widget,
                    args=(
                        "app",
                        "upload_post_youtube_privacy_status",
                        "upload_post_youtube_privacy_status_selectbox",
                        lambda value: value,
                    ),
                )
                if upload_post_youtube_privacy_status != app_settings.get(
                    "upload_post_youtube_privacy_status", "public"
                ):
                    _set_runtime_config(
                        "app",
                        "upload_post_youtube_privacy_status",
                        upload_post_youtube_privacy_status,
                    )

                # 受众声明只影响 YouTube 发布，不改变生成内容或其它平台的请求。
                # 使用真正的布尔选项，避免把展示文字或字符串当成 API 参数。
                saved_audience = app_settings.get(
                    "upload_post_youtube_made_for_kids", False
                )
                audience_labels = {
                    False: tr("Not Made for Kids"),
                    True: tr("Made for Kids"),
                }
                made_for_kids = st.selectbox(
                    tr("YouTube Audience"),
                    options=[False, True],
                    # 非法配置保持未选择，不在打开设置时擅自改成非儿童声明。
                    index=int(saved_audience)
                    if isinstance(saved_audience, bool)
                    else None,
                    format_func=audience_labels.get,
                    help=tr("YouTube Audience Help"),
                    key="upload_post_youtube_made_for_kids_selectbox",
                    on_change=save_setting_from_widget,
                    args=(
                        "app",
                        "upload_post_youtube_made_for_kids",
                        "upload_post_youtube_made_for_kids_selectbox",
                        lambda value: value,
                    ),
                )
                if isinstance(made_for_kids, bool):
                    _set_runtime_config(
                        "app", "upload_post_youtube_made_for_kids", made_for_kids
                    )

            upload_post_auto_upload = st.checkbox(
                tr("Enable Auto-Publish"),
                value=is_auto,
                key="upload_post_auto_upload_checkbox",
                on_change=save_setting_from_widget,
                args=(
                    "app",
                    "upload_post_auto_upload",
                    "upload_post_auto_upload_checkbox",
                    lambda value: value,
                ),
            )
            if upload_post_auto_upload != is_auto:
                _set_runtime_config(
                    "app", "upload_post_auto_upload", upload_post_auto_upload
                )


def render_vicevox_settings(app_settings, *, tr):
    st.subheader("ViceVox")
    for name, label, widget, default in (
        ("enabled", "Enable ViceVox Integration", st.checkbox, False),
        ("api_key", "ViceVox API Key", st.text_input, ""),
        ("workspace_id", "ViceVox Workspace ID", st.text_input, ""),
        ("account_ids", "ViceVox Account IDs (comma-separated)", st.text_input, []),
        ("auto_upload", "Automatically publish finished videos to ViceVox", st.checkbox, False),
    ):
        setting = f"vicevox_{name}"
        key = f"{setting}_input"
        value = app_settings.get(setting, default)
        options = {"type": "password"} if name == "api_key" else {}
        widget(
            tr(label), value=", ".join(value) if name == "account_ids" else value,
            key=key, on_change=save_setting_from_widget,
            args=("app", setting, key, _account_ids if name == "account_ids" else lambda v: v),
            **options,
        )


def _account_ids(value):
    return list(dict.fromkeys(item.strip() for item in value.split(",") if item.strip()))
