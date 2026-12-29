"""Material-provider settings, including independent video credential and model forms."""

import os

import streamlit as st

from app.config import config
from app.providers.material.registry import VIDEO_SOURCE_GROUPS
from app.services import (
    clipcloud,
    infistar_video,
    jalapeno_video,
    metaso_minimax,
    muapi,
    modelflare_video,
    ofox,
    useapi,
    volcengine_seedance,
)
from webui.core.settings import _set_runtime_config
from webui.core.widgets import (
    localized_widget_key,
    save_setting_from_widget,
    stable_selectbox,
)
from webui.settings.material import (
    material_credential_label,
    render_material_image_settings,
    render_material_library_settings,
    render_wavespeed_settings,
)


def render_video_provider_settings(provider, app_settings, *, tr):
    """Render one supported form; leave the specialized providers to their caller."""
    if provider == "metaso_minimax":
        metaso_api_key = st.text_input(
            material_credential_label("Metaso MiniMax API Key", tr=tr),
            value=str(app_settings.get("metaso_minimax_api_key", "") or "").strip(),
            type="password",
            help=tr("Metaso MiniMax API Key Help"),
            key="metaso_minimax_api_key_input",
            on_change=save_setting_from_widget,
            args=(
                "app",
                "metaso_minimax_api_key",
                "metaso_minimax_api_key_input",
                lambda value: value.strip(),
            ),
        )
        _set_runtime_config("app", "metaso_minimax_api_key", metaso_api_key.strip())
        configured_metaso_base_url = str(
            app_settings.get(
                "metaso_minimax_base_url",
                metaso_minimax.DEFAULT_BASE_URL,
            )
            or metaso_minimax.DEFAULT_BASE_URL
        ).strip()
        metaso_base_url = st.text_input(
            tr("Base Url"),
            value=(
                ""
                if configured_metaso_base_url == metaso_minimax.DEFAULT_BASE_URL
                else configured_metaso_base_url
            ),
            placeholder=metaso_minimax.DEFAULT_BASE_URL,
            key="metaso_minimax_base_url_input",
            on_change=save_setting_from_widget,
            args=(
                "app",
                "metaso_minimax_base_url",
                "metaso_minimax_base_url_input",
                lambda value: value.strip() or metaso_minimax.DEFAULT_BASE_URL,
            ),
        )
        _set_runtime_config(
            "app",
            "metaso_minimax_base_url",
            metaso_base_url.strip() or metaso_minimax.DEFAULT_BASE_URL,
        )
        configured_metaso_resolution = (
            str(
                app_settings.get(
                    "metaso_minimax_resolution",
                    metaso_minimax.DEFAULT_RESOLUTION,
                )
            )
            .strip()
            .upper()
        )
        metaso_resolution_options = sorted(
            metaso_minimax.SUPPORTED_RESOLUTIONS,
            key=lambda value: value != metaso_minimax.DEFAULT_RESOLUTION,
        )
        resolution_is_valid = (
            configured_metaso_resolution in metaso_minimax.SUPPORTED_RESOLUTIONS
        )
        if not resolution_is_valid:
            # 分辨率直接影响计费。手工配置错误时保留原值并要求用户
            # 主动选择，不能在打开设置弹窗时静默改成价格更高的 2K。
            st.error(
                tr("Metaso MiniMax Invalid Resolution").format(
                    value=configured_metaso_resolution,
                    supported=", ".join(metaso_resolution_options),
                )
            )
        metaso_resolution = st.selectbox(
            tr("Provider Field Resolution"),
            options=metaso_resolution_options,
            index=(
                metaso_resolution_options.index(configured_metaso_resolution)
                if resolution_is_valid
                else None
            ),
            key="metaso_minimax_resolution_input",
            help=tr("Metaso MiniMax Resolution Help"),
            placeholder=tr("Select Metaso MiniMax Resolution"),
            on_change=save_setting_from_widget,
            args=(
                "app",
                "metaso_minimax_resolution",
                "metaso_minimax_resolution_input",
                lambda value: value,
            ),
        )
        if metaso_resolution is not None:
            _set_runtime_config("app", "metaso_minimax_resolution", metaso_resolution)
    elif provider == "ofox":
        ofox_api_key = st.text_input(
            material_credential_label("OFox API Key", tr=tr),
            value=str(app_settings.get("ofox_api_key", "") or ""),
            type="password",
            key="ofox_api_key_input",
            on_change=save_setting_from_widget,
            args=(
                "app",
                "ofox_api_key",
                "ofox_api_key_input",
                lambda value: value.strip(),
            ),
        )
        _set_runtime_config("app", "ofox_api_key", ofox_api_key.strip())
        ofox_model = st.text_input(
            tr("Model Name"),
            value=str(
                app_settings.get(
                    "ofox_text_to_video_model",
                    ofox.DEFAULT_MODEL_ID,
                )
                or ofox.DEFAULT_MODEL_ID
            ),
            key="ofox_text_to_video_model_input",
            on_change=save_setting_from_widget,
            args=(
                "app",
                "ofox_text_to_video_model",
                "ofox_text_to_video_model_input",
                lambda value: value.strip(),
            ),
        )
        _set_runtime_config("app", "ofox_text_to_video_model", ofox_model.strip())
        configured_ofox_base_url = str(
            app_settings.get("ofox_base_url", ofox.DEFAULT_BASE_URL)
            or ofox.DEFAULT_BASE_URL
        ).strip()
        ofox_base_url = st.text_input(
            tr("Base Url"),
            value=(
                ""
                if configured_ofox_base_url == ofox.DEFAULT_BASE_URL
                else configured_ofox_base_url
            ),
            placeholder=ofox.DEFAULT_BASE_URL,
            key="ofox_base_url_input",
            on_change=save_setting_from_widget,
            args=(
                "app",
                "ofox_base_url",
                "ofox_base_url_input",
                lambda value: value.strip() or ofox.DEFAULT_BASE_URL,
            ),
        )
        _set_runtime_config(
            "app",
            "ofox_base_url",
            ofox_base_url.strip() or ofox.DEFAULT_BASE_URL,
        )
        ofox_vendor_options = [
            (tr("OFox Vendor BytePlus"), "byteplus"),
            (tr("OFox Vendor Volcengine"), "volcengine"),
            (tr("OFox Vendor Auto"), ""),
        ]
        configured_ofox_vendor = str(
            app_settings.get("ofox_provider", ofox.DEFAULT_PROVIDER_TYPE) or ""
        ).strip()
        if configured_ofox_vendor not in {value for _, value in ofox_vendor_options}:
            # 用户在 config.toml 手工钉定了其它厂商名时保留该选择，
            # 避免打开设置页就被下拉框覆盖回默认值。
            ofox_vendor_options.append((configured_ofox_vendor, configured_ofox_vendor))
        selected_ofox_vendor = stable_selectbox(
            tr("OFox Upstream Vendor"),
            options=[value for _, value in ofox_vendor_options],
            default_value=configured_ofox_vendor,
            key="ofox_provider_select",
            format_func=lambda value: dict(
                (v, label) for label, v in ofox_vendor_options
            )[value],
            help=tr("OFox Upstream Vendor Help"),
            on_change=save_setting_from_widget,
            args=(
                "app",
                "ofox_provider",
                localized_widget_key("ofox_provider_select"),
                lambda value: value,
            ),
        )
        _set_runtime_config("app", "ofox_provider", selected_ofox_vendor)
    elif provider == "loomloom":
        app_config_snapshot = config.snapshot_config_with_pending(config.app)
        if (
            str(app_config_snapshot.get("llm_provider", "") or "").lower()
            == "shengsuanyun"
        ):
            # 大模型 Provider 已选胜算云时，视频生成直接复用
            # 同一密钥，不再展示一个容易引起歧义的独立输入框。
            st.caption(tr("Shengsuan Cloud API Key Reused"))
        else:
            configured_loomloom_token = str(
                app_config_snapshot.get("loomloom_api_token", "") or ""
            ).strip()
            loomloom_api_token = st.text_input(
                material_credential_label("Shengsuan Cloud API Key", tr=tr),
                value=configured_loomloom_token,
                type="password",
                key="loomloom_api_token_input",
                help=tr("Shengsuan Cloud API Key Help"),
                placeholder=tr("Shengsuan Cloud API Key Placeholder"),
                on_change=save_setting_from_widget,
                args=(
                    "app",
                    "loomloom_api_token",
                    "loomloom_api_token_input",
                    lambda value: value.strip(),
                ),
            ).strip()
            _set_runtime_config("app", "loomloom_api_token", loomloom_api_token)
    elif provider == "volcengine_seedance":
        seedance_api_key_value = str(
            app_settings.get("volcengine_seedance_api_key", "") or ""
        ).strip()
        shared_ark_api_key = str(
            app_settings.get("volcengine_api_key", "") or ""
        ).strip()
        environment_ark_api_key = os.getenv("VOLCENGINE_ARK_API_KEY", "").strip()
        seedance_reuses_llm_key = bool(
            not seedance_api_key_value
            and not environment_ark_api_key
            and shared_ark_api_key
        )
        if seedance_reuses_llm_key:
            # Keep the credential reuse hint beside the actual input.
            st.caption(tr("Reusing LLM API Key"))
        seedance_api_key = st.text_input(
            material_credential_label("Volcano Engine Ark API Key", tr=tr),
            value=seedance_api_key_value,
            type="password",
            help=tr("Volcano Engine Ark API Key Help"),
            key="volcengine_seedance_api_key_input",
            on_change=save_setting_from_widget,
            args=(
                "app",
                "volcengine_seedance_api_key",
                "volcengine_seedance_api_key_input",
                lambda value: value.strip(),
            ),
        )
        _set_runtime_config(
            "app", "volcengine_seedance_api_key", seedance_api_key.strip()
        )
        configured_seedance_model = str(
            app_settings.get(
                "volcengine_seedance_model",
                volcengine_seedance.DEFAULT_MODEL_ID,
            )
            or volcengine_seedance.DEFAULT_MODEL_ID
        ).strip()
        seedance_model = st.text_input(
            tr("Volcano Engine Seedance Model"),
            # 内置默认值通过 placeholder 展示，用户自定义的
            # 模型或接入点 ID 仍作为真实值展示和保存。
            value=(
                ""
                if configured_seedance_model == volcengine_seedance.DEFAULT_MODEL_ID
                else configured_seedance_model
            ),
            placeholder=volcengine_seedance.DEFAULT_MODEL_ID,
            key="volcengine_seedance_model_input",
            on_change=save_setting_from_widget,
            args=(
                "app",
                "volcengine_seedance_model",
                "volcengine_seedance_model_input",
                lambda value: value.strip() or volcengine_seedance.DEFAULT_MODEL_ID,
            ),
        )
        _set_runtime_config(
            "app",
            "volcengine_seedance_model",
            seedance_model.strip() or volcengine_seedance.DEFAULT_MODEL_ID,
        )
        configured_seedance_base_url = str(
            app_settings.get(
                "volcengine_seedance_base_url",
                volcengine_seedance.DEFAULT_BASE_URL,
            )
            or volcengine_seedance.DEFAULT_BASE_URL
        ).strip()
        seedance_base_url = st.text_input(
            tr("Base Url"),
            value=(
                ""
                if configured_seedance_base_url == volcengine_seedance.DEFAULT_BASE_URL
                else configured_seedance_base_url
            ),
            placeholder=volcengine_seedance.DEFAULT_BASE_URL,
            key="volcengine_seedance_base_url_input",
            on_change=save_setting_from_widget,
            args=(
                "app",
                "volcengine_seedance_base_url",
                "volcengine_seedance_base_url_input",
                lambda value: value.strip() or volcengine_seedance.DEFAULT_BASE_URL,
            ),
        )
        _set_runtime_config(
            "app",
            "volcengine_seedance_base_url",
            seedance_base_url.strip() or volcengine_seedance.DEFAULT_BASE_URL,
        )
    elif provider == "infistar":
        infistar_video_key = st.text_input(
            material_credential_label("Infistar Video API Key", tr=tr),
            value=str(app_settings.get("infistar_video_api_key", "") or ""),
            type="password",
            key="infistar_video_api_key_input",
            on_change=save_setting_from_widget,
            args=(
                "app",
                "infistar_video_api_key",
                "infistar_video_api_key_input",
                lambda value: value.strip(),
            ),
        )
        _set_runtime_config("app", "infistar_video_api_key", infistar_video_key.strip())
        infistar_video_base_url = st.text_input(
            tr("Base Url"),
            value=str(app_settings.get("infistar_video_base_url", "") or ""),
            placeholder=infistar_video.DEFAULT_BASE_URL,
            key="infistar_video_base_url_input",
            on_change=save_setting_from_widget,
            args=(
                "app",
                "infistar_video_base_url",
                "infistar_video_base_url_input",
                lambda value: value.strip(),
            ),
        )
        _set_runtime_config(
            "app", "infistar_video_base_url", infistar_video_base_url.strip()
        )
    elif provider == "muapi":
        muapi_api_key = st.text_input(
            material_credential_label("MuAPI API Key", tr=tr),
            value=str(app_settings.get("muapi_api_key", "") or ""),
            type="password",
            help=tr("MuAPI API Key Help"),
            key="muapi_api_key_input",
            on_change=save_setting_from_widget,
            args=(
                "app",
                "muapi_api_key",
                "muapi_api_key_input",
                lambda value: value.strip(),
            ),
        )
        _set_runtime_config("app", "muapi_api_key", muapi_api_key.strip())
        configured_muapi_base_url = str(
            app_settings.get("muapi_base_url", muapi.DEFAULT_BASE_URL)
            or muapi.DEFAULT_BASE_URL
        ).strip()
        muapi_base_url = st.text_input(
            tr("Base Url"),
            value=(
                ""
                if configured_muapi_base_url == muapi.DEFAULT_BASE_URL
                else configured_muapi_base_url
            ),
            placeholder=muapi.DEFAULT_BASE_URL,
            key="muapi_base_url_input",
            help=tr("MuAPI Base URL Help"),
            on_change=save_setting_from_widget,
            args=(
                "app",
                "muapi_base_url",
                "muapi_base_url_input",
                lambda value: value.strip() or muapi.DEFAULT_BASE_URL,
            ),
        )
        _set_runtime_config(
            "app",
            "muapi_base_url",
            muapi_base_url.strip() or muapi.DEFAULT_BASE_URL,
        )
        configured_muapi_endpoint = str(
            app_settings.get("muapi_video_endpoint", muapi.DEFAULT_ENDPOINT)
            or muapi.DEFAULT_ENDPOINT
        ).strip()
        muapi_endpoint = st.text_input(
            tr("MuAPI Video Endpoint"),
            value=(
                ""
                if configured_muapi_endpoint == muapi.DEFAULT_ENDPOINT
                else configured_muapi_endpoint
            ),
            placeholder=muapi.DEFAULT_ENDPOINT,
            key="muapi_video_endpoint_input",
            help=tr("MuAPI Video Endpoint Help"),
            on_change=save_setting_from_widget,
            args=(
                "app",
                "muapi_video_endpoint",
                "muapi_video_endpoint_input",
                lambda value: value.strip() or muapi.DEFAULT_ENDPOINT,
            ),
        )
        _set_runtime_config(
            "app",
            "muapi_video_endpoint",
            muapi_endpoint.strip() or muapi.DEFAULT_ENDPOINT,
        )
        configured_muapi_resolution = str(
            app_settings.get("muapi_resolution", muapi.DEFAULT_RESOLUTION)
            or muapi.DEFAULT_RESOLUTION
        ).strip()
        muapi_resolution = st.text_input(
            tr("Provider Field Resolution"),
            value=(
                ""
                if configured_muapi_resolution == muapi.DEFAULT_RESOLUTION
                else configured_muapi_resolution
            ),
            placeholder=muapi.DEFAULT_RESOLUTION,
            key="muapi_resolution_input",
            help=tr("MuAPI Resolution Help"),
            on_change=save_setting_from_widget,
            args=(
                "app",
                "muapi_resolution",
                "muapi_resolution_input",
                lambda value: value.strip() or muapi.DEFAULT_RESOLUTION,
            ),
        )
        _set_runtime_config(
            "app",
            "muapi_resolution",
            muapi_resolution.strip() or muapi.DEFAULT_RESOLUTION,
        )
    else:
        return False
    return True


def _change_jalapeno_model():
    """切换模型时仅替换官方地址，保留用户填写的代理地址。"""
    model, default_base = jalapeno_video.video_defaults({
        "jalapeno_video_model": st.session_state.jalapeno_video_model_input,
    })
    _set_runtime_config("app", "jalapeno_video_model", model)
    base_key = "jalapeno_video_base_url_input"
    base = st.session_state.get(base_key, "").strip()
    if not base or jalapeno_video.is_official_video_url(base):
        st.session_state[base_key] = default_base
        _set_runtime_config("app", "jalapeno_video_base_url", default_base)


def _render_jalapeno_provider_settings(*, tr):
    """默认值直接填入；独立视频配置不依赖当前选择的大模型 Provider。"""
    snapshot = config.snapshot_config_with_pending(config.app)
    configured_model, configured_base = jalapeno_video.video_defaults(snapshot)
    key = st.text_input(
        material_credential_label("Jalapeno Cloud Video API Key", tr=tr),
        value=str(snapshot.get("jalapeno_video_api_key", "") or ""),
        type="password",
        key="jalapeno_video_api_key_input",
        help=tr("Jalapeno Cloud Video Key Help"),
        on_change=save_setting_from_widget,
        args=(
            "app",
            "jalapeno_video_api_key",
            "jalapeno_video_api_key_input",
            lambda value: value.strip(),
        ),
    ).strip()
    _set_runtime_config("app", "jalapeno_video_api_key", key)
    if (
        not key
        and not os.getenv("JALAPENO_VIDEO_API_KEY", "").strip()
        and str(snapshot.get("jalapeno_api_key", "") or "").strip()
    ):
        st.caption(tr("Jalapeno Cloud Video Key Reused"))
    models = list(jalapeno_video.MODEL_URLS)
    if configured_model not in models:
        models.append(configured_model)
    model = st.selectbox(
        tr("Model Name"),
        options=models,
        index=models.index(configured_model),
        accept_new_options=True,
        key="jalapeno_video_model_input",
        on_change=_change_jalapeno_model,
    )
    model = (model or configured_model).strip()
    _set_runtime_config("app", "jalapeno_video_model", model)
    # 首次打开或主动清空时显示实际使用的地址，保留非空的自定义地址。
    base_key = "jalapeno_video_base_url_input"
    if not st.session_state.get(base_key, "").strip():
        st.session_state[base_key] = configured_base
    base = st.text_input(
        tr("Base Url"),
        help=tr("Jalapeno Cloud Video Base URL Help"),
        key=base_key,
        on_change=save_setting_from_widget,
        args=(
            "app",
            "jalapeno_video_base_url",
            base_key,
            lambda value: value.strip(),
        ),
    ).strip()
    _set_runtime_config("app", "jalapeno_video_base_url", base)
    try:
        jalapeno_video.resolve_tasks_url(configured_model, base)
    except jalapeno_video.JalapenoVideoError:
        st.warning(tr("Jalapeno Cloud Video Invalid Base URL"))
    resolution = stable_selectbox(
        tr("Provider Field Resolution"),
        options=sorted(
            volcengine_seedance.SUPPORTED_RESOLUTIONS, key=lambda value: int(value[:-1])
        ),
        default_value=str(
            snapshot.get("jalapeno_video_resolution", "")
            or jalapeno_video.DEFAULT_RESOLUTION
        ),
        key="jalapeno_video_resolution_select",
        on_change=save_setting_from_widget,
        args=(
            "app",
            "jalapeno_video_resolution",
            localized_widget_key("jalapeno_video_resolution_select"),
            lambda value: value,
        ),
    )
    _set_runtime_config("app", "jalapeno_video_resolution", resolution)


def _render_video_key(settings, config_key, label, *, tr):
    widget_key = f"{config_key}_input"
    key = st.text_input(
        material_credential_label(label, tr=tr), value=str(settings.get(config_key) or ""),
        type="password", key=widget_key, on_change=save_setting_from_widget,
        args=("app", config_key, widget_key, str.strip),
    )
    _set_runtime_config("app", config_key, key.strip())


def _render_yir_provider_settings(settings, *, tr):
    config_key = "yir_api_key"
    widget_key = f"{config_key}_input"
    key = st.text_input(
        material_credential_label("Yir API Key", tr=tr), value=str(settings.get(config_key) or ""),
        type="password", key=widget_key, on_change=save_setting_from_widget,
        args=("app", config_key, widget_key, str.strip),
    )
    _set_runtime_config("app", config_key, key.strip())


def _render_pixelrouter_provider_settings(settings, *, tr):
    config_key = "pixelrouter_api_key"
    widget_key = f"{config_key}_input"
    key = st.text_input(
        material_credential_label("Pixel Router API Key", tr=tr), value=str(settings.get(config_key) or ""),
        type="password", key=widget_key, on_change=save_setting_from_widget,
        args=("app", config_key, widget_key, str.strip),
    )
    _set_runtime_config("app", config_key, key.strip())


def _render_martllm_provider_settings(settings, *, tr):
    config_key = "martllm_api_key"
    widget_key = f"{config_key}_input"
    key = st.text_input(
        material_credential_label("MartLLM API Key", tr=tr), value=str(settings.get(config_key) or ""),
        type="password", key=widget_key, on_change=save_setting_from_widget,
        args=("app", config_key, widget_key, str.strip),
    )
    _set_runtime_config("app", config_key, key.strip())


def _render_imagineart_provider_settings(settings, *, tr):
    config_key = "imagineart_api_key"
    widget_key = f"{config_key}_input"
    key = st.text_input(
        material_credential_label("ImagineArt API Key", tr=tr),
        value=str(settings.get(config_key) or ""),
        type="password", key=widget_key, on_change=save_setting_from_widget,
        args=("app", config_key, widget_key, str.strip),
    )
    _set_runtime_config("app", config_key, key.strip())


def _render_studiorouter_provider_settings(settings, *, tr):
    config_key = "studiorouter_api_key"
    widget_key = f"{config_key}_input"
    key = st.text_input(
        material_credential_label("Studio Router API Key", tr=tr),
        value=str(settings.get(config_key) or ""),
        type="password", key=widget_key, on_change=save_setting_from_widget,
        args=("app", config_key, widget_key, str.strip),
    )
    _set_runtime_config("app", config_key, key.strip())


def _render_modelflare_provider_settings(*, tr):
    snapshot = config.snapshot_config_with_pending(config.app)
    for suffix, label, options in (
        ("api_key", "Modelflare Video API Key", {"type": "password"}),
        ("base_url", "Base Url", {"placeholder": modelflare_video.DEFAULT_BASE_URL}),
    ):
        config_key = f"modelflare_video_{suffix}"
        widget_key = f"{config_key}_input"
        value = st.text_input(
            material_credential_label(label, tr=tr) if suffix == "api_key" else tr(label),
            value=str(snapshot.get(config_key) or ""), key=widget_key,
            on_change=save_setting_from_widget, args=("app", config_key, widget_key, str.strip),
            **options,
        )
        _set_runtime_config("app", config_key, value.strip())


def _render_clipcloud_provider_settings(app_settings, *, tr):
    api_key = st.text_input(
        material_credential_label("ClipCloud API Key", tr=tr),
        value=str(app_settings.get("clipcloud_api_key", "") or ""),
        type="password",
        help=tr("ClipCloud API Key Help"),
        key="clipcloud_api_key_input",
        on_change=save_setting_from_widget,
        args=("app", "clipcloud_api_key", "clipcloud_api_key_input", str.strip),
    )
    _set_runtime_config("app", "clipcloud_api_key", api_key.strip())
    # Resolve labels now: the format function also runs outside the script run,
    # where translations are not available.
    labels = {"": tr("ClipCloud Style Auto")}
    labels.update(
        {name: f"{name} ({width}x{height})" for name, (width, height) in clipcloud.STYLES.items()}
    )
    configured = str(app_settings.get("clipcloud_style", "") or "").strip()
    if configured not in labels:
        # Keep an unknown saved style visible instead of silently replacing it.
        labels[configured] = configured
        st.error(tr("Unsupported ClipCloud Style").format(style=configured))
    style = stable_selectbox(
        tr("ClipCloud Style"),
        options=list(labels),
        default_value=configured,
        key="clipcloud_style_select",
        format_func=labels.get,
        help=tr("ClipCloud Style Help"),
        on_change=save_setting_from_widget,
        args=("app", "clipcloud_style", localized_widget_key("clipcloud_style_select"), str),
    )
    _set_runtime_config("app", "clipcloud_style", style)


def _render_useapi_token_input(widget_key, app_settings, *, tr):
    """
    The video and image sections edit one shared token and can be on screen
    together, so each shows the saved value and writes only when edited;
    otherwise the section rendered last would overwrite the other's edit.
    """
    st.session_state[widget_key] = str(app_settings.get("useapi_api_token", "") or "")
    st.text_input(
        material_credential_label("useapi.net API Token", tr=tr, token=True),
        type="password",
        help=tr("useapi.net API Token Help"),
        key=widget_key,
        on_change=save_setting_from_widget,
        args=("app", "useapi_api_token", widget_key, lambda value: value.strip()),
    )


def _render_useapi_quality_settings(model, *, tr):
    """Resolution (Kling: quality mode) and Google Flow upscale for ``model``.

    Only the values the selected model accepts are offered, and each model
    keeps its own widget, so switching models never carries a value over to a
    model that would reject it.
    """
    settings = dict(config.snapshot_config_with_pending(config.app))
    settings["useapi_video_model"] = model
    resolutions = useapi.resolution_options(model)
    if resolutions:
        resolution = stable_selectbox(
            tr("useapi.net Resolution"),
            options=list(resolutions),
            default_value=useapi.resolution_for(model, settings),
            key=f"useapi_resolution_select_{model}",
            format_func={
                value: useapi.resolution_label(model, value) for value in resolutions
            }.get,
            help=tr("useapi.net Resolution Help"),
        )
        _set_runtime_config("app", "useapi_resolution", resolution)
        settings["useapi_resolution"] = resolution
    upscales = useapi.upscale_options(model, settings)
    if upscales:
        upscale_labels = {
            "": tr("useapi.net Upscale None"),
            "720p": "720p",
            "1080p": "1080p",
            "4K": "4K",
        }
        upscale = stable_selectbox(
            tr("useapi.net Upscale"),
            options=list(upscales),
            default_value=useapi.upscale_for(model, settings),
            key=f"useapi_upscale_select_{model}",
            format_func=upscale_labels.get,
            help=tr("useapi.net Upscale Help"),
        )
        _set_runtime_config("app", "useapi_upscale", upscale)


def useapi_selected_image_model(settings=None):
    """The configured Nano Banana model, or the default when it is not offered."""
    if settings is None:
        settings = config.snapshot_config_with_pending(config.app)
    try:
        return useapi.image_model_id(settings)
    except useapi.UseAPIError:
        return useapi.DEFAULT_IMAGE_MODEL


def useapi_model_label(model, *, tr):
    """Model label for the UI; a few labels are translated, the rest are names."""
    key = f"useapi_model_label.{model}"
    translated = tr(key)
    return useapi.model_label(model) if translated == key else translated


def useapi_selected_model(settings=None):
    """The configured useapi.net model, or the default when it is not offered."""
    if settings is None:
        settings = config.snapshot_config_with_pending(config.app)
    try:
        return useapi.model_id(settings)
    except useapi.UseAPIError:
        return useapi.DEFAULT_MODEL


def render_material_provider_settings(provider, *, tr):
    app_settings = config.snapshot_config_with_pending(config.app)
    if provider == "aigei" or provider in VIDEO_SOURCE_GROUPS["stock_video"]:
        render_material_library_settings(provider, app_settings, tr=tr)
    elif render_video_provider_settings(provider, app_settings, tr=tr):
        return
    elif provider == "jalapeno":
        _render_jalapeno_provider_settings(tr=tr)
    elif provider == "modelflare":
        _render_modelflare_provider_settings(tr=tr)
    elif provider == "hiapi":
        _render_video_key(app_settings, "hiapi_video_api_key", "HiAPI Video API Key", tr=tr)
    elif provider == "hotapi":
        _render_video_key(app_settings, "hotapi_video_api_key", "HotAPI Video API Key", tr=tr)
    elif provider == "yir":
        _render_yir_provider_settings(app_settings, tr=tr)
    elif provider == "pixelrouter":
        _render_pixelrouter_provider_settings(app_settings, tr=tr)
    elif provider == "martllm":
        _render_martllm_provider_settings(app_settings, tr=tr)
    elif provider == "imagineart":
        _render_imagineart_provider_settings(app_settings, tr=tr)
    elif provider == "loopling":
        _render_video_key(app_settings, "loopling_api_key", "loopling API Key", tr=tr)
    elif provider == "studiorouter":
        _render_studiorouter_provider_settings(app_settings, tr=tr)
    elif provider == "beatapi":
        _render_video_key(app_settings, "beatapi_video_api_key", "BeatAPI Video API Key", tr=tr)
    elif provider == "genmagic":
        genmagic_api_key = st.text_input(
            material_credential_label("GenMagic API Key", tr=tr),
            value=str(app_settings.get("genmagic_api_key", "") or ""),
            type="password",
            help=tr("GenMagic API Key Help"),
            key="genmagic_api_key_input",
            on_change=save_setting_from_widget,
            args=("app", "genmagic_api_key", "genmagic_api_key_input", str.strip),
        )
        _set_runtime_config("app", "genmagic_api_key", genmagic_api_key.strip())
        genmagic_model = st.text_input(
            tr("GenMagic Video Model"),
            value=str(app_settings.get("genmagic_video_model", "") or ""),
            placeholder=tr("GenMagic Video Model Placeholder"),
            key="genmagic_video_model_input",
            help=tr("GenMagic Video Model Help"),
            on_change=save_setting_from_widget,
            args=("app", "genmagic_video_model", "genmagic_video_model_input", str.strip),
        )
        _set_runtime_config("app", "genmagic_video_model", genmagic_model.strip())
        genmagic_resolution = st.text_input(
            tr("GenMagic Resolution"),
            value=str(app_settings.get("genmagic_resolution", "") or ""),
            placeholder=tr("GenMagic Resolution Placeholder"),
            key="genmagic_resolution_input",
            help=tr("GenMagic Resolution Help"),
            on_change=save_setting_from_widget,
            args=("app", "genmagic_resolution", "genmagic_resolution_input", str.strip),
        )
        _set_runtime_config("app", "genmagic_resolution", genmagic_resolution.strip())
    elif provider == "wavespeed":
        render_wavespeed_settings(tr=tr)
    elif provider == "useapi":
        _render_useapi_token_input("useapi_api_token_input", app_settings, tr=tr)
        useapi_model = stable_selectbox(
            tr("Model Name"),
            options=list(useapi.MODELS),
            default_value=useapi_selected_model(),
            key="useapi_video_model_select",
            # Resolve labels now: the format function also runs outside the
            # script run, where translations are not available.
            format_func={
                model_id: useapi_model_label(model_id, tr=tr) for model_id in useapi.MODELS
            }.get,
            help=tr("useapi.net Video Model Help"),
            on_change=save_setting_from_widget,
            args=(
                "app",
                "useapi_video_model",
                localized_widget_key("useapi_video_model_select"),
                lambda value: value,
            ),
        )
        _set_runtime_config("app", "useapi_video_model", useapi_model)
        _render_useapi_quality_settings(useapi_model, tr=tr)
    elif provider == "useapi_image":
        _render_useapi_token_input("useapi_image_api_token_input", app_settings, tr=tr)
        useapi_image_model = stable_selectbox(
            tr("Model Name"),
            options=list(useapi.IMAGE_MODELS),
            default_value=useapi_selected_image_model(),
            key="useapi_image_model_select",
            format_func=useapi.image_model_label,
            help=tr("useapi.net Image Model Help"),
            on_change=save_setting_from_widget,
            args=(
                "app",
                "useapi_image_model",
                localized_widget_key("useapi_image_model_select"),
                lambda value: value,
            ),
        )
        _set_runtime_config("app", "useapi_image_model", useapi_image_model)
    elif provider == "clipcloud_image":
        _render_clipcloud_provider_settings(app_settings, tr=tr)
    elif provider in {"codex_image", "openai_image"}:
        render_material_image_settings(provider, app_settings, tr=tr)
