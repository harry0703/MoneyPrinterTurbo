"""The Auto-Publish settings area and setup links."""

import streamlit as st

from app.services import supabird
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


SUPABIRD_API_KEYS_URL = "https://x.supabird.io/dashboard?tab=account&view=api"
TIKTOK_MUSIC_CONFIRMATION_URL = (
    "https://www.tiktok.com/legal/page/global/music-usage-confirmation/en"
)


def _save_supabird_setting(key, value, saved):
    if value != saved:
        _set_runtime_config("app", key, value)


def _supabird_widget(widget, key, label, default, suffix="input", **kwargs):
    """A settings widget that saves itself as soon as it changes."""
    widget_key = f"{key}_{suffix}"
    value = widget(
        label,
        key=widget_key,
        on_change=save_setting_from_widget,
        args=("app", key, widget_key, lambda value: value),
        **kwargs,
    )
    _save_supabird_setting(key, value, default)
    return value


def render_supabird_settings(app_settings, *, tr):
    st.divider()
    st.markdown("**SupaBird**")
    st.caption(tr("SupaBird Description"))

    with st.container(key="supabird_settings"):
        saved = app_settings.get("supabird_enabled", False) is True
        _supabird_widget(
            st.checkbox, "supabird_enabled", tr("Enable SupaBird Integration"),
            saved, suffix="checkbox", value=saved,
        )

        saved = app_settings.get("supabird_api_key", "")
        _supabird_widget(
            st.text_input, "supabird_api_key", tr("SupaBird API Key"), saved,
            value=saved, type="password",
            help=tr("SupaBird API Key Help").format(
                api_keys_url=SUPABIRD_API_KEYS_URL
            ),
        )

        saved = app_settings.get("supabird_social_set", "")
        _supabird_widget(
            st.text_input, "supabird_social_set", tr("SupaBird Social Set"), saved,
            value=saved, help=tr("SupaBird Social Set Help"),
        )

        saved = app_settings.get("supabird_networks", supabird.DEFAULT_NETWORKS)
        labels = {
            "x": "X",
            "linkedin": "LinkedIn",
            "threads": "Threads",
            "bluesky": "Bluesky",
            "instagram": "Instagram",
            "tiktok": "TikTok",
        }
        networks = st.multiselect(
            tr("Platforms"),
            options=list(supabird.NETWORKS),
            default=[n for n in saved if n in supabird.NETWORKS],
            format_func=labels.get,
            key="supabird_networks_multiselect",
            on_change=save_setting_from_widget,
            args=(
                "app", "supabird_networks", "supabird_networks_multiselect",
                lambda value: value,
            ),
        )
        _save_supabird_setting("supabird_networks", networks, saved)

        saved = app_settings.get("supabird_publish_mode", "draft")
        modes = {
            "draft": tr("SupaBird Save as Draft"),
            "next_slot": tr("SupaBird Schedule in Next Free Slot"),
        }
        mode = _supabird_widget(
            st.selectbox, "supabird_publish_mode", tr("SupaBird Publish Mode"), saved,
            suffix="selectbox", options=list(supabird.PUBLISH_MODES),
            index=supabird.PUBLISH_MODES.index(saved)
            if saved in supabird.PUBLISH_MODES
            else 0,
            format_func=modes.get,
        )

        # TikTok needs both answers before a post can be scheduled. SupaBird
        # asks that neither is chosen for the user; a draft needs neither.
        if mode == "next_slot" and "tiktok" in networks:
            saved = app_settings.get("supabird_tiktok_privacy", "")
            privacy_labels = {
                "PUBLIC_TO_EVERYONE": tr("SupaBird TikTok Everyone"),
                "MUTUAL_FOLLOW_FRIENDS": tr("SupaBird TikTok Friends"),
                "FOLLOWER_OF_CREATOR": tr("SupaBird TikTok Followers"),
                "SELF_ONLY": tr("SupaBird TikTok Only Me"),
            }
            privacy = st.selectbox(
                tr("SupaBird TikTok Privacy"),
                options=list(supabird.TIKTOK_PRIVACY_LEVELS),
                index=supabird.TIKTOK_PRIVACY_LEVELS.index(saved)
                if saved in supabird.TIKTOK_PRIVACY_LEVELS
                else None,
                format_func=privacy_labels.get,
                key="supabird_tiktok_privacy_selectbox",
            )
            if privacy:
                _save_supabird_setting("supabird_tiktok_privacy", privacy, saved)

            saved = app_settings.get("supabird_tiktok_music_consent", False) is True
            _supabird_widget(
                st.checkbox, "supabird_tiktok_music_consent",
                tr("SupaBird TikTok Music Consent").format(
                    url=TIKTOK_MUSIC_CONFIRMATION_URL
                ),
                saved, suffix="checkbox", value=saved,
            )

        saved = app_settings.get("supabird_auto_upload", False) is True
        _supabird_widget(
            st.checkbox, "supabird_auto_upload", tr("SupaBird Auto Send"),
            saved, suffix="checkbox", value=saved,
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
