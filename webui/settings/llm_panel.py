"""LLM settings UI: browsing providers, credentials, account login and tests."""

import time

import requests
import streamlit as st
from loguru import logger

from app.config import config
from app.models.llm_provider import DEFAULT_LLM_PROVIDER_ID, LLM_PROVIDER_REGISTRY, get_llm_provider, normalize_provider_override
from app.providers.llm.transport import REDIRECT_BASE_URL_HINT, sanitize_error_message
from app.services import llm
from app.utils.request_logging import trace_http_call
from webui.core.settings import _set_runtime_config
from webui.core.widgets import save_setting_from_widget
from webui.settings.llm import format_llm_connection_error, get_llm_provider_label, get_llm_provider_tips, render_service_endpoint_selector
from webui.settings.navigation import activate_settings_provider, claude_settings_status, llm_provider_readiness, on_provider_filter_change, select_llm_for_settings
from webui.settings.provider_panel import (
    provider_manager_columns, render_provider_activation, render_provider_guide,
    render_provider_heading, render_provider_manager_list,
)


@st.cache_data(ttl=300, show_spinner=False)
def get_groq_model_ids(api_key: str, base_url: str) -> list[str]:
    if not api_key:
        return []

    normalized_base_url = (
        (base_url or "https://api.groq.com/openai/v1").strip().rstrip("/")
    )
    models_url = f"{normalized_base_url}/models"

    try:
        response = trace_http_call(
            "GET", requests.get,
            models_url,
            headers={"Authorization": f"Bearer {api_key}"},
            timeout=10,
            allow_redirects=False,
        )
        if isinstance(response.status_code, int) and 300 <= response.status_code < 400:
            response.close()
            raise ValueError(
                f"groq models endpoint returned HTTP {response.status_code} redirect "
                f"({REDIRECT_BASE_URL_HINT})"
            )
        response.raise_for_status()
        payload = response.json()
        data = payload.get("data", [])

        model_ids = []
        for item in data:
            if isinstance(item, dict):
                model_id = item.get("id")
                if isinstance(model_id, str) and model_id.strip():
                    model_ids.append(model_id.strip())

        return sorted(set(model_ids))
    except Exception as e:
        detail = sanitize_error_message(e, credentials=(api_key,))
        logger.warning(f"failed to fetch groq models: {detail}")
        return []


def render_llm_settings(middle_config_panel, app_settings, *, tr, tr_optional, locales):
    with middle_config_panel:
        if middle_config_panel.open:
            # 列表顺序、默认 label 和稳定 provider id 全部来自 Registry；locale
            # 只覆盖展示文案，不再让 Main.py 维护第二份 Provider 列表。
            llm_provider_ids = [
                provider.provider_id for provider in LLM_PROVIDER_REGISTRY
            ]
            llm_provider_labels = {
                provider.provider_id: get_llm_provider_label(
                    provider, tr_optional=tr_optional
                )
                for provider in LLM_PROVIDER_REGISTRY
            }
            saved_llm_provider = str(
                app_settings.get("llm_provider") or DEFAULT_LLM_PROVIDER_ID
            ).lower()
            llm_provider = st.session_state.get("settings_llm_browse", saved_llm_provider)
            if llm_provider not in llm_provider_ids:
                llm_provider = (
                    saved_llm_provider if saved_llm_provider in llm_provider_ids
                    else DEFAULT_LLM_PROVIDER_ID
                )
            st.session_state["settings_llm_browse"] = llm_provider
            provider_list, llm_form_panel, llm_guide_panel = (
                provider_manager_columns("llm")
            )
            # Reserve the heading before the form. Render readiness after
            # handling edits and connection tests, so it is current in this run.
            llm_heading = llm_form_panel.container(gap=None)
            llm_provider_spec = get_llm_provider(llm_provider)
            if llm_provider_spec is None:
                # 正常情况下列表选项全部来自 Registry，不会进入该分支；保留
                # 明确错误用于诊断损坏的 session state 或后续接入遗漏。
                raise RuntimeError(f"unsupported llm provider: {llm_provider}")

            fields = {
                suffix: app_settings.get(llm_provider_spec.config_key(suffix))
                for suffix in ("api_key", "base_url", "model_name")
            }
            malformed = {
                suffix for suffix, value in fields.items()
                if value is not None and not isinstance(value, str)
            }
            llm_api_key = "" if "api_key" in malformed else fields["api_key"] or ""
            configured_llm_base_url = (
                "" if "base_url" in malformed else fields["base_url"] or ""
            )
            llm_default_base_url = llm_provider_spec.effective_default_base_url
            llm_base_url = (
                "" if "base_url" in malformed
                else configured_llm_base_url or llm_default_base_url
            )
            llm_model_name = llm_provider_spec.resolve_model_name(
                fields["model_name"], configured_llm_base_url
            )

            provider_tip_context = {}
            selected_service_endpoint = None
            if llm_provider_spec.service_endpoints:
                with llm_form_panel:
                    selected_service_endpoint = render_service_endpoint_selector(
                        llm_provider_spec,
                        configured_base_url=configured_llm_base_url,
                        malformed_base_url="base_url" in malformed,
                        has_api_key=bool(llm_api_key.strip()),
                        tr=tr,
                        tr_optional=tr_optional,
                    )
                if selected_service_endpoint:
                    llm_base_url = selected_service_endpoint.base_url
                    provider_tip_context.update(
                        {
                            "api_key_url": selected_service_endpoint.api_key_url,
                            "default_base_url": selected_service_endpoint.base_url,
                            "model_docs_url": selected_service_endpoint.model_docs_url,
                        }
                    )
                else:
                    # 自定义模式只保留用户明确保存的地址，不将某个标准区域伪装
                    # 成自定义值。输入为空时配置不会持久化，下一次仍回到兼容默认。
                    llm_base_url = str(configured_llm_base_url or "").strip()

            if llm_provider == "ollama":
                llm_default_base_url = config.get_default_ollama_base_url()
                if not llm_base_url:
                    llm_base_url = llm_default_base_url
                docker_hint = ""
                if config.is_running_in_container():
                    docker_hint = tr_optional(
                        "llm_provider_tips.ollama.docker_hint",
                        fallback_language="en",
                    )
                provider_tip_context["docker_hint"] = docker_hint

            tips = get_llm_provider_tips(
                llm_provider,
                locales=locales,
                ui_language=st.session_state.get("ui_language", "en"),
                **provider_tip_context,
            )

            st_llm_api_key = llm_api_key
            if llm_provider_spec.show_api_key:
                st_llm_api_key = llm_form_panel.text_input(
                    tr("API Key"),
                    value=llm_api_key,
                    type="password",
                    key=f"{llm_provider}_api_key_input",
                    on_change=save_setting_from_widget,
                    args=(
                        "app",
                        llm_provider_spec.config_key("api_key"),
                        f"{llm_provider}_api_key_input",
                        lambda value: value,
                    ),
                )

            st_llm_base_url = llm_base_url
            if llm_provider_spec.show_base_url:
                st_llm_base_url = llm_form_panel.text_input(
                    tr("Base Url"),
                    value=llm_base_url,
                    key=(
                        f"{llm_provider}_base_url_"
                        f"{selected_service_endpoint.endpoint_id}_input"
                        if selected_service_endpoint
                        else f"{llm_provider}_base_url_custom_input"
                    ),
                    disabled=selected_service_endpoint is not None,
                    on_change=save_setting_from_widget,
                    args=(
                        "app",
                        llm_provider_spec.config_key("base_url"),
                        f"{llm_provider}_base_url_"
                        f"{selected_service_endpoint.endpoint_id}_input"
                        if selected_service_endpoint
                        else f"{llm_provider}_base_url_custom_input",
                        lambda value, llm_default_base_url=llm_default_base_url: (
                            normalize_provider_override(value, llm_default_base_url)
                        ),
                    ),
                )
            st_llm_model_name = ""
            if llm_provider == "openai_codex":
                from webui.accounts.codex_models import render_codex_model_selector

                with llm_form_panel:
                    st_llm_model_name = render_codex_model_selector(
                        llm_model_name,
                        tr,
                        on_change=lambda model, provider=llm_provider_spec: (
                            _set_runtime_config(
                                "app",
                                provider.config_key("model_name"),
                                normalize_provider_override(
                                    model, provider.default_model
                                ),
                            )
                        ),
                    )
            elif llm_provider == "openai_chatgpt":
                from webui.accounts.chatgpt_login import render_chatgpt_login
                from webui.accounts.chatgpt_models import render_chatgpt_model_selector

                with llm_form_panel:
                    if middle_config_panel.open:
                        # Keep the nested polling fragment's delta paths separate
                        # from the model selector and connection-test controls.
                        with st.container(key="chatgpt_login_panel"):
                            render_chatgpt_login(tr)
                    st_llm_model_name = render_chatgpt_model_selector(
                        llm_model_name,
                        tr,
                        on_change=lambda model, provider=llm_provider_spec: (
                            _set_runtime_config(
                                "app",
                                provider.config_key("model_name"),
                                normalize_provider_override(
                                    model, provider.default_model
                                ),
                            )
                        ),
                    )
            elif llm_provider == "groq":
                effective_api_key = st_llm_api_key or llm_api_key
                effective_base_url = st_llm_base_url or llm_base_url
                groq_models = () if malformed else get_groq_model_ids(
                    api_key=effective_api_key,
                    base_url=effective_base_url,
                )

                if groq_models:
                    # Discovery is advisory: do not replace a saved custom
                    # model just because the current catalog omits it.
                    groq_models = list(groq_models)
                    if llm_model_name and llm_model_name not in groq_models:
                        groq_models.insert(0, llm_model_name)
                    selected_index = (
                        groq_models.index(llm_model_name)
                        if llm_model_name in groq_models else 0
                    )

                    st_llm_model_name = llm_form_panel.selectbox(
                        tr("Model Name"),
                        options=groq_models,
                        index=selected_index,
                        key="groq_model_name_select",
                        on_change=save_setting_from_widget,
                        args=(
                            "app",
                            llm_provider_spec.config_key("model_name"),
                            "groq_model_name_select",
                            lambda value, llm_provider_spec=llm_provider_spec: (
                                normalize_provider_override(
                                    value, llm_provider_spec.default_model
                                )
                            ),
                        ),
                    )
                else:
                    st_llm_model_name = llm_form_panel.text_input(
                        tr("Model Name"),
                        value=llm_model_name,
                        key="groq_model_name_input",
                        on_change=save_setting_from_widget,
                        args=(
                            "app",
                            llm_provider_spec.config_key("model_name"),
                            "groq_model_name_input",
                            lambda value, llm_provider_spec=llm_provider_spec: (
                                normalize_provider_override(
                                    value, llm_provider_spec.default_model
                                )
                            ),
                        ),
                    )
                    if effective_api_key:
                        llm_form_panel.caption(tr("Groq Model List Load Failed"))
                    else:
                        llm_form_panel.caption(
                            tr("Groq API Key Required for Model List")
                        )
            else:
                st_llm_model_name = llm_form_panel.text_input(
                    tr("Model Name"),
                    value=llm_model_name,
                    key=f"{llm_provider}_model_name_input",
                    on_change=save_setting_from_widget,
                    args=(
                        "app",
                        llm_provider_spec.config_key("model_name"),
                        f"{llm_provider}_model_name_input",
                        lambda value, llm_provider_spec=llm_provider_spec: (
                            normalize_provider_override(
                                value, llm_provider_spec.default_model
                            )
                        ),
                    ),
                )
            # 输入框展示 Registry 默认值，但配置只保存真实的用户覆盖值。
            # 这样默认模型、Base URL 更新后，未自定义的用户能够自动跟随。
            # Rendering must not repair a malformed override implicitly or
            # turn an invalid endpoint into a live request at the default.
            # Explicit widget edits are saved by their callbacks above.
            if "api_key" not in malformed:
                _set_runtime_config(
                    "app", llm_provider_spec.config_key("api_key"), st_llm_api_key
                )
            if "base_url" not in malformed:
                _set_runtime_config(
                    "app",
                    llm_provider_spec.config_key("base_url"),
                    normalize_provider_override(st_llm_base_url, llm_default_base_url),
                )
            if "model_name" not in malformed:
                _set_runtime_config(
                    "app",
                    llm_provider_spec.config_key("model_name"),
                    normalize_provider_override(
                        st_llm_model_name, llm_provider_spec.default_model
                    ),
                )

            # Provider 专用字段也由 Registry 声明。例如 Cloudflare AI Gateway
            # 需要 Account ID；以后新增类似字段时无需再在 Main.py 增加判断。
            for field in llm_provider_spec.extra_fields:
                field_config_key = llm_provider_spec.config_key(field.config_suffix)
                field_value = llm_form_panel.text_input(
                    tr(field.label_key),
                    value=(
                        app_settings.get(field_config_key, "")
                        or field.default_value
                    ),
                    type="password" if field.secret else "default",
                    key=f"{llm_provider}_{field.config_suffix}_input",
                    on_change=save_setting_from_widget,
                    args=(
                        "app",
                        field_config_key,
                        f"{llm_provider}_{field.config_suffix}_input",
                        lambda value, field=field: normalize_provider_override(
                            value, field.default_value
                        ),
                    ),
                )
                _set_runtime_config(
                    "app",
                    field_config_key,
                    normalize_provider_override(
                        field_value,
                        field.default_value,
                    ),
                )

            if llm_provider == "openai_codex" and middle_config_panel.open:
                from webui.accounts.codex_login import render_codex_login

                with llm_form_panel.container():
                    render_codex_login(tr)

            if llm_provider == "kimi_code" and middle_config_panel.open:
                from app.services import kimi_code_oauth
                from webui.accounts.kimi_login import render_kimi_login

                # 给嵌套 fragment 独立的容器，轮询重绘不占用后续控件的位置。
                with llm_form_panel.container():
                    render_kimi_login(
                        kimi_code_oauth.resolve_region(st_llm_base_url), tr
                    )

            actions = llm_form_panel.container(
                horizontal=True, gap="small", key="provider_manager_llm_actions",
            )
            test_requested = actions.button(
                tr("Test LLM Connection"),
                key="test_llm_connection_button",
                width="content",
                type="secondary",
                icon=":material/network_check:",
            )
            render_provider_activation(
                actions, "llm", llm_provider, saved_llm_provider,
                tr=tr, on_activate=activate_settings_provider,
            )
            if test_requested:
                if llm_provider == "claude_code":
                    from webui.settings.provider_readiness import claude_cli_identity

                    st.session_state.pop("settings_claude_verification", None)
                with config.try_runtime_config_lock() as lock_acquired:
                    if not lock_acquired:
                        llm_form_panel.warning(tr("Runtime Configuration Busy"))
                    else:
                        with llm_form_panel.spinner(tr("Testing LLM Connection")):
                            test_config = {
                                **config.snapshot_config_with_pending(config.app),
                                "llm_provider": llm_provider,
                            }
                            identity = (
                                claude_cli_identity(test_config)
                                if llm_provider == "claude_code" else None
                            )
                            connection_ok, connection_error, connection_elapsed = (
                                llm.test_connection(app_config=test_config)
                            )
                            if connection_ok and identity is not None:
                                st.session_state["settings_claude_verification"] = (
                                    identity, time.monotonic()
                                )

                if not lock_acquired:
                    connection_ok = None
                elif connection_ok:
                    llm_form_panel.success(
                        tr("LLM Connection Test Succeeded").format(
                            provider=llm_provider_labels[llm_provider],
                            model=st_llm_model_name or "-",
                            elapsed=f"{connection_elapsed:.2f}",
                        )
                    )
                else:
                    connection_error = format_llm_connection_error(
                        llm_provider,
                        st_llm_base_url,
                        connection_error,
                        tr=tr,
                        tr_optional=tr_optional,
                    )
                    llm_form_panel.error(
                        tr("LLM Connection Test Failed").format(
                            error=connection_error
                        )
                    )

            current_settings = config.snapshot_config_with_pending(config.app)
            configured_llm = llm_provider_readiness(current_settings)
            claude_status = claude_settings_status(current_settings)
            status_overrides = {
                "claude_code": tr({
                    "missing": "Claude CLI Not Installed",
                    "unverified": "Claude CLI Unverified",
                    "verified": "Provider Configured",
                }[claude_status])
            }
            with provider_list:
                render_provider_manager_list(
                    "llm", llm_provider_ids, llm_provider_labels,
                    configured_llm,
                    saved_llm_provider, llm_provider, select_llm_for_settings,
                    tr=tr, on_filter_change=on_provider_filter_change,
                    llm_groups=True, status_overrides=status_overrides,
                )
            render_provider_heading(
                llm_heading, llm_provider_labels[llm_provider],
                llm_provider, saved_llm_provider, configured_llm,
                tr=tr, status_override=status_overrides.get(llm_provider),
            )
            if tips:
                from webui.settings.provider_manager import provider_guide_body

                render_provider_guide(llm_guide_panel, provider_guide_body(tips), tr=tr)
