"""Material provider setup guides and source-specific settings forms."""

import streamlit as st

from app.config import config
from app.providers.material.registry import VIDEO_SOURCE_GROUPS
from app.services import (
    aigei, beatapi_video, imagineart_video, jalapeno_video, loopling_video, martllm_video, modelflare_video,
    pixelrouter_video, studiorouter_video, yir_video,
)
from webui.core.settings import _set_runtime_config
from webui.core.widgets import save_setting_from_widget
from webui.settings.provider_panel import render_provider_guide

AIGEI_WEBUI_UTM = (
    "utm_source=webui&utm_medium=sponsorship&utm_campaign=moneyprinterturbo"
)
# 素材设置与视频来源说明共用推广入口，避免两个位置的链接参数不一致。
OFOX_REFERRAL_URL = (
    "https://ofox.ai/?utm_source=github"
    "&utm_medium=sponsorship&utm_content=moneyprinterturbo"
)


def _get_material_api_keys(config_key):
    """将配置中的素材 API Key 统一转换为 WebUI 可编辑字符串。"""
    api_keys = config.snapshot_config_with_pending(config.app).get(config_key, [])
    if isinstance(api_keys, str):
        api_keys = [api_keys]
    return ", ".join(api_keys)


def _save_material_api_keys(config_key, value):
    """保存逗号分隔的素材 API Key，并允许用户显式清空旧配置。"""
    normalized_value = value.replace(" ", "")
    _set_runtime_config(
        "app",
        config_key,
        normalized_value.split(",") if normalized_value else [],
    )


def _save_settings_api_keys(config_key, widget_key):
    _save_material_api_keys(config_key, st.session_state.get(widget_key, ""))


def render_material_guide(panel, provider, group_help, *, tr):
    """Keep setup instructions and referral links visible without changing fields."""
    guide_keys = {
        "pexels": ("Pexels API Key",),
        "pixabay": ("Pixabay API Key",),
        "coverr": ("Coverr API Key",),
        "metaso_minimax": ("Metaso MiniMax H3 Help", "Metaso MiniMax API Key Help"),
        "loomloom": ("Shengsuan Cloud API Key Help",),
        "volcengine_seedance": (
            "Volcano Engine Seedance Help",
            "Volcano Engine Ark API Key Help",
        ),
        "infistar": ("Infistar Video Key Help",),
        "hiapi": ("HiAPI Video Key Help",),
        "hotapi": ("HotAPI Video Key Help",),
        "jalapeno": ("Jalapeno Cloud Video Help", "Jalapeno Cloud Video Base URL Help"),
        "wavespeed": ("WaveSpeed AI Video Help",),
        "muapi": ("MuAPI AI Video Help", "MuAPI API Key Help"),
        "comfyui_wan": ("Local Wan Video Help",),
        "useapi": ("useapi.net AI Video Help", "useapi.net API Token Help"),
        "useapi_image": (
            "useapi.net Nano Banana Images Help",
            "useapi.net API Token Help",
        ),
        "clipcloud_image": ("ClipCloud AI Images Help", "ClipCloud API Key Help"),
        "codex_image": ("codex.image.help",),
        "fooocus": ("Local Fooocus Image Help",),
        "openai_image": (
            "OpenAI Image Configuration Example",
            "OpenAI Image API Key Help",
        ),
    }
    messages = [group_help, *(tr(key) for key in guide_keys.get(provider, ()))]
    if provider == "jalapeno":
        for model, (base, path) in jalapeno_video.MODEL_URLS.items():
            messages.append(f"**{model}**  \n`{base}{path}`")
        messages.append(tr("Jalapeno Cloud Video Key Help"))
    elif provider == "aigei":
        # Keep the same tracked links as the credential field.
        messages.extend(
            (
                tr("Aigei API Key Link").format(
                    url=f"https://www.aigei.com/open/console/apikey?{AIGEI_WEBUI_UTM}&utm_content=api_key",
                ),
                tr("Aigei Asset Library Link").format(
                    url=f"https://www.aigei.com/?{AIGEI_WEBUI_UTM}&utm_content=asset_library",
                ),
            )
        )
    elif provider == "ofox":
        messages.append(f"[OfoxAI]({OFOX_REFERRAL_URL}) · {tr('OFox AI Video Help')}")
    elif provider == "modelflare":
        messages.append(
            tr("Modelflare Video Key Help").format(
                api_key_url=modelflare_video.API_KEY_URL,
                docs_url=modelflare_video.DOCS_URL,
            )
        )
    elif provider == "yir":
        messages.append(
            tr("Yir API Key Help").format(
                api_key_url=yir_video.API_KEY_URL,
                docs_url=yir_video.DOCS_URL,
            )
        )
    elif provider == "pixelrouter":
        messages.append(
            tr("Pixel Router API Key Help").format(
                api_key_url=pixelrouter_video.API_KEY_URL,
                docs_url=pixelrouter_video.DOCS_URL,
            )
        )
    elif provider == "martllm":
        messages.append(
            tr("MartLLM API Key Help").format(
                api_key_url=martllm_video.API_KEY_URL,
                docs_url=martllm_video.DOCS_URL,
            )
        )
    elif provider == "imagineart":
        messages.append(
            tr("ImagineArt API Key Help").format(
                api_key_url=imagineart_video.API_KEY_URL,
                docs_url=imagineart_video.DOCS_URL,
            )
        )
    elif provider == "loopling":
        messages.append(
            tr("loopling API Key Help").format(
                api_key_url=loopling_video.API_KEY_URL,
                docs_url=loopling_video.DOCS_URL,
            )
        )
    elif provider == "studiorouter":
        messages.append(
            tr("Studio Router API Key Help").format(
                api_key_url=studiorouter_video.API_KEY_URL,
                docs_url=studiorouter_video.DOCS_URL,
            )
        )
    elif provider == "beatapi":
        messages.append(
            tr("BeatAPI API Key Help").format(
                api_key_url=beatapi_video.API_KEY_URL,
                docs_url=beatapi_video.DOCS_URL,
            )
        )
    render_provider_guide(panel, *messages, tr=tr)


def material_credential_label(key, *, tr, token=False):
    from webui.settings.provider_manager import credential_field_label

    # The generic API Key translation in some locales includes a required
    # badge used by other forms. These providers can reuse credentials.
    generic = (
        tr("Provider Field API Token")
        if token
        else tr("API Key").split(" (:red[", 1)[0]
    )
    return credential_field_label(tr(key), generic)


def render_material_library_settings(provider, app_settings, *, tr):
    if provider == "aigei":
        key = st.text_input(
            material_credential_label("Aigei API Key", tr=tr),
            value=aigei.api_key(app_settings),
            type="password",
            key="aigei_api_key_input",
            on_change=save_setting_from_widget,
            args=("app", "aigei_api_key", "aigei_api_key_input", str.strip),
        )
        _set_runtime_config("app", "aigei_api_key", key.strip())
    elif provider in VIDEO_SOURCE_GROUPS["stock_video"]:
        labels = {
            "pexels": "Pexels API Key",
            "pixabay": "Pixabay API Key",
            "coverr": "Coverr API Key",
        }
        config_key = f"{provider}_api_keys"
        value = st.text_input(
            material_credential_label(labels[provider], tr=tr),
            value=_get_material_api_keys(config_key),
            type="password",
            key=f"{config_key}_input",
            on_change=_save_settings_api_keys,
            args=(config_key, f"{config_key}_input"),
        )
        _save_material_api_keys(config_key, value)


def render_material_image_settings(provider, app_settings, *, tr):
    if provider == "codex_image":
        from webui.accounts.codex_models import render_codex_model_selector

        codex_image_model = render_codex_model_selector(
            str(app_settings.get("codex_image_model_name", "") or ""),
            tr,
            prefix="codex_image",
            on_change=lambda model: _set_runtime_config(
                "app", "codex_image_model_name", model
            ),
        )
        _set_runtime_config("app", "codex_image_model_name", codex_image_model)
        codex_image_timeout = st.text_input(
            tr("codex.image.timeout"),
            value=str(app_settings.get("codex_image_timeout") or "300"),
            placeholder="300",
            key="codex_image_timeout_input",
            on_change=save_setting_from_widget,
            args=(
                "app",
                "codex_image_timeout",
                "codex_image_timeout_input",
                lambda value: value.strip(),
            ),
        )
        _set_runtime_config("app", "codex_image_timeout", codex_image_timeout.strip())
        from webui.accounts.codex_login import render_codex_login

        with st.container():
            render_codex_login(tr)
    elif provider == "fooocus":
        # Shares the ComfyUI server with the Local Wan video source.
        address = st.text_input(
            tr("ComfyUI Address"),
            value=str(app_settings.get("comfyui_wan_base_url", "") or ""),
            placeholder="http://127.0.0.1:8188",
            key="fooocus_comfyui_address_input",
            on_change=save_setting_from_widget,
            args=("app", "comfyui_wan_base_url", "fooocus_comfyui_address_input", str.strip),
        )
        _set_runtime_config("app", "comfyui_wan_base_url", address.strip())
    elif provider == "openai_image":
        openai_image_base_url = st.text_input(
            tr("Base Url"),
            value=str(app_settings.get("openai_image_base_url", "") or ""),
            placeholder="https://api.openai.com/v1",
            key="openai_image_base_url_input",
            on_change=save_setting_from_widget,
            args=(
                "app",
                "openai_image_base_url",
                "openai_image_base_url_input",
                lambda value: value.strip(),
            ),
        )
        _set_runtime_config(
            "app", "openai_image_base_url", openai_image_base_url.strip()
        )

        openai_image_api_key = _get_material_api_keys("openai_image_api_keys")
        openai_image_api_key = st.text_input(
            material_credential_label("OpenAI Image API Key", tr=tr),
            value=openai_image_api_key,
            type="password",
            help=tr("OpenAI Image API Key Help"),
            key="openai_image_api_keys_input",
            on_change=_save_settings_api_keys,
            args=("openai_image_api_keys", "openai_image_api_keys_input"),
        )
        _save_material_api_keys("openai_image_api_keys", openai_image_api_key)

        openai_image_model = st.text_input(
            tr("Model Name"),
            value=str(app_settings.get("openai_image_model", "") or ""),
            placeholder="gpt-image-2",
            key="openai_image_model_input",
            on_change=save_setting_from_widget,
            args=(
                "app",
                "openai_image_model",
                "openai_image_model_input",
                lambda value: value.strip(),
            ),
        )
        _set_runtime_config("app", "openai_image_model", openai_image_model.strip())
        # 只展示参考值，不将 OpenAI 官方端点写成默认配置。
        # 兼容服务的 Base URL 和模型 ID 没有统一值；留空不会让
        # 用户在未知情时误连官方付费接口，也不会覆盖旧配置。

        with st.expander(tr("OpenAI Image Advanced Settings"), expanded=False):
            openai_image_size = st.text_input(
                tr("OpenAI Image Size"),
                value=str(app_settings.get("openai_image_size", "") or ""),
                placeholder="1024x1536",
                help=tr("OpenAI Image Size Help"),
                key="openai_image_size_input",
                on_change=save_setting_from_widget,
                args=(
                    "app",
                    "openai_image_size",
                    "openai_image_size_input",
                    lambda value: value.strip(),
                ),
            )
            _set_runtime_config("app", "openai_image_size", openai_image_size.strip())

            openai_image_prompt_template = st.text_input(
                tr("OpenAI Image Prompt Template"),
                value=str(app_settings.get("openai_image_prompt_template", "") or ""),
                placeholder="cinematic photo of {term}, photorealistic",
                help=tr("OpenAI Image Prompt Template Help"),
                key="openai_image_prompt_template_input",
                on_change=save_setting_from_widget,
                args=(
                    "app",
                    "openai_image_prompt_template",
                    "openai_image_prompt_template_input",
                    lambda value: value.strip(),
                ),
            )
            _set_runtime_config(
                "app",
                "openai_image_prompt_template",
                openai_image_prompt_template.strip(),
            )


def render_wavespeed_settings(*, tr):
    wavespeed_api_key = _get_material_api_keys("wavespeed_api_keys")
    wavespeed_api_key = st.text_input(
        material_credential_label("WaveSpeed API Key", tr=tr),
        value=wavespeed_api_key,
        type="password",
        key="wavespeed_api_keys_input",
        on_change=_save_settings_api_keys,
        args=("wavespeed_api_keys", "wavespeed_api_keys_input"),
    )
    _save_material_api_keys("wavespeed_api_keys", wavespeed_api_key)
