"""LLM settings presentation and regional endpoint selection."""

import re

import streamlit as st
from loguru import logger

from app.models.llm_provider import get_llm_provider, normalize_provider_override
from webui.core.settings import _set_runtime_config
from webui.core.widgets import localized_widget_key, stable_selectbox

CUSTOM_LLM_ENDPOINT_ID = "custom"


def get_llm_provider_tips(provider_id, *, locales, ui_language, **kwargs):
    # LLM provider 说明文案统一使用 `llm_provider_tips.<provider_id>` 规则。
    # 这样新增 provider 时只需要在 locale 中补文案；没有文案时不展示提示块，
    # 避免 Main.py 里继续堆叠大量中英文硬编码说明。
    provider = get_llm_provider(provider_id)
    if provider is None:
        return ""

    # Provider 配置说明目前统一维护中文和英文两套规范模板；其它界面语言
    # 统一使用英文，避免在 locale 中复制英文后长期不同步。后续某个语种完成
    # 全量翻译后，再将它加入这里的独立维护范围。
    tips_language = ui_language if ui_language in {"zh", "en"} else "en"
    tips = (
        locales.get(tips_language, {}).get("Translation", {}).get(provider.tips_key, "")
    )
    if not tips:
        return tips

    service_endpoint = provider.preferred_service_endpoint(
        prefer_international=tips_language == "en"
    )
    api_key_url = (
        service_endpoint.api_key_url
        if service_endpoint
        else provider.effective_api_key_url()
    )
    format_context = {
        "api_key_url": api_key_url,
        "default_model": provider.default_model,
        "default_base_url": (
            service_endpoint.base_url
            if service_endpoint
            else provider.effective_default_base_url
        ),
        "model_docs_url": (
            service_endpoint.model_docs_url
            if service_endpoint and service_endpoint.model_docs_url
            else provider.effective_model_docs_url(
                prefer_international=tips_language == "en"
            )
        ),
        **{
            f"default_{field.config_suffix}": field.default_value
            for field in provider.extra_fields
        },
        **kwargs,
    }
    try:
        return tips.format(**format_context)
    except Exception as e:
        logger.warning(f"format llm provider tips failed: {provider_id}, {e}")
        return tips


def format_llm_connection_error(provider_id, base_url, error, *, tr, tr_optional):
    """为可明确定位的鉴权错误补充配置检查建议，同时保留原始响应。"""
    error_text = str(error or "").strip()
    if provider_id in {"openai_codex", "openai_chatgpt"}:
        if provider_id == "openai_chatgpt":
            from app.services.chatgpt_oauth import ERROR_MESSAGES

            message_prefix = "chatgpt.oauth"
        else:
            from app.services.codex_oauth import ERROR_MESSAGES

            message_prefix = "codex.oauth"

        for key, message in ERROR_MESSAGES.items():
            if error_text == message:
                return tr(f"{message_prefix}.{key}")
        prefix, _, suffix = ERROR_MESSAGES["http_error"].partition("{status}")
        status_match = re.fullmatch(
            rf"{re.escape(prefix)}(\d+){re.escape(suffix)}",
            error_text,
        )
        if status_match:
            return tr(f"{message_prefix}.http_error").format(status=status_match[1])
    normalized_error = error_text.lower()
    authentication_markers = (
        "401",
        "authentication",
        "invalid api key",
        "invalid_api_key",
        "unauthorized",
    )
    provider = get_llm_provider(provider_id)
    if (
        provider is None
        or not provider.service_endpoints
        or not any(marker in normalized_error for marker in authentication_markers)
    ):
        return error_text

    message = tr_optional(
        provider.authentication_error_key,
        fallback_language="en",
    )
    if not message:
        return error_text
    return message.format(base_url=base_url or "-", error=error_text)


def get_llm_provider_label(provider, *, tr_optional):
    return tr_optional(provider.label_key) or provider.default_label


def _save_settings_endpoint(provider, widget_key):
    endpoint_id = st.session_state.get(widget_key)
    endpoint = next(
        (
            item
            for item in provider.service_endpoints
            if item.endpoint_id == endpoint_id
        ),
        None,
    )
    if endpoint:
        _set_runtime_config(
            "app",
            provider.config_key("base_url"),
            normalize_provider_override(
                endpoint.base_url, provider.effective_default_base_url
            ),
        )


def render_service_endpoint_selector(
    provider, *, configured_base_url, malformed_base_url, has_api_key, tr, tr_optional
):
    # Kimi 等 Provider 的中国站和国际站使用不同账号体系。只让用户
    # 选择服务区域，再由 Registry 同步 API 申请入口和 Base URL，
    # 避免手工组合错误。已有空 Base URL 配置继续沿用中国站，只有
    # 尚未填写 Key 的全新配置才根据界面语言推荐对应入口。
    selected_service_endpoint = (
        None
        if malformed_base_url
        else provider.select_service_endpoint(
            configured_base_url,
            has_api_key=has_api_key,
            prefer_international=(st.session_state.get("ui_language", "en") != "zh"),
        )
    )
    endpoint_options = [
        endpoint.endpoint_id for endpoint in provider.service_endpoints
    ] + [CUSTOM_LLM_ENDPOINT_ID]
    default_endpoint_id = (
        selected_service_endpoint.endpoint_id
        if selected_service_endpoint
        else CUSTOM_LLM_ENDPOINT_ID
    )
    endpoint_labels = {
        endpoint.endpoint_id: (
            tr_optional(
                provider.endpoint_label_key(endpoint.endpoint_id),
                fallback_language="en",
            )
            or endpoint.default_label
        )
        for endpoint in provider.service_endpoints
    }
    endpoint_labels[CUSTOM_LLM_ENDPOINT_ID] = (
        tr_optional("Custom API Endpoint", fallback_language="en")
        or "Custom API Endpoint"
    )
    selected_endpoint_id = stable_selectbox(
        tr_optional(
            provider.endpoint_selector_label_key,
            fallback_language="en",
        )
        or tr("API Platform"),
        options=endpoint_options,
        default_value=default_endpoint_id,
        key=f"{provider.provider_id}_service_endpoint_select",
        on_change=_save_settings_endpoint,
        args=(
            provider,
            localized_widget_key(f"{provider.provider_id}_service_endpoint_select"),
        ),
        format_func=lambda endpoint_id: endpoint_labels[endpoint_id],
        help=(
            tr_optional(
                provider.endpoint_selector_help_key,
                fallback_language="en",
            )
            or None
        ),
    )
    return next(
        (
            endpoint
            for endpoint in provider.service_endpoints
            if endpoint.endpoint_id == selected_endpoint_id
        ),
        None,
    )
