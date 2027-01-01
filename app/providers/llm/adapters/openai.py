"""OpenAI Chat Completions and Responses protocol operations.

This adapter owns OpenAI-family client construction and cleanup; the service
owns configuration resolution and user-facing error classification.
"""

import time

from loguru import logger
from openai import AzureOpenAI, OpenAI
from openai.types.chat import ChatCompletion

from app.providers.llm.response import (
    _extract_chat_completion_text,
    _extract_inband_error,
    _format_error_detail,
    _normalize_text_response,
    _reject_truncated_response,
)
from app.providers.llm.transport import (
    close_transport,
    disable_client_redirects,
    sdk_transport_options,
    summarize_html_document,
)
from app.utils.request_logging import trace_sdk_call


def _raise_invalid_chat_response(
    response, llm_provider: str, *, credentials=()
) -> None:
    if isinstance(response, str):
        html_summary = summarize_html_document(
            response, credentials=credentials
        )
        if html_summary is not None:
            _, title = html_summary
            detail = f" ({title})" if title else ""
            raise ValueError(
                f"[{llm_provider}] returned an HTML page{detail} instead of JSON; "
                "verify that base_url points to the OpenAI-compatible API endpoint "
                "(usually ending in /v1)."
            )
    raise Exception(
        f'[{llm_provider}] returned an invalid response: "{response}", please check your network '
        f"connection and try again."
    )


def chat_completion(
    client, *, prompt, model_name, llm_provider, base_url, credentials=()
) -> str:
    response = trace_sdk_call(
        llm_provider, base_url, client.chat.completions.create,
        model=model_name, messages=[{"role": "user", "content": prompt}]
    )
    if response:
        if isinstance(response, ChatCompletion):
            return _extract_chat_completion_text(
                response, llm_provider, credentials=credentials
            )
        _raise_invalid_chat_response(
            response, llm_provider, credentials=credentials
        )
    else:
        raise Exception(
            f"[{llm_provider}] returned an empty response, please check your network connection and try again."
        )


def responses_completion(
    client, *, prompt, model_name, llm_provider, base_url, credentials=()
) -> str:
    # APIXO 的 GPT 模型仅支持 Responses；未完成的响应可能带有部分
    # 正文，必须先确认完成状态，避免把截断文案交给配音和素材生成。
    response = trace_sdk_call(
        llm_provider, base_url, client.responses.create,
        model=model_name, input=prompt,
    )
    status = getattr(response, "status", None)
    if status != "completed":
        detail = _extract_inband_error(
            response, credentials=credentials
        ) or _format_error_detail(
            getattr(response, "incomplete_details", None),
            credentials=credentials,
        )
        suffix = f": {detail}" if detail else ""
        raise ValueError(
            f"[{llm_provider}] response did not complete "
            f"(status={status}){suffix}"
        )
    return _normalize_text_response(
        getattr(response, "output_text", None), llm_provider
    )

ADAPTERS = frozenset({
    "openai_compatible", "openai_responses", "azure",
    "cloudflare_ai_gateway", "kimi_code", "modelscope",
})


def generate(
    *, adapter, prompt, model_name, llm_provider, api_key, base_url,
    api_version, extra_values, request_timeout, max_retries, credentials,
    default_headers=None,
) -> str:
    sdk_client = None
    sdk_stream = None
    try:
        if adapter == "cloudflare_ai_gateway":
            account_id = extra_values["account_id"]
            gateway_id = extra_values["gateway_id"]
            # Cloudflare 当前推荐的 AI Gateway REST API 兼容 OpenAI SDK。
            # Account ID 用于构造统一端点，Gateway ID 通过请求头选择；这里
            # 不再调用 Workers AI 的 /ai/run/{model} 专用接口。
            client = sdk_client = disable_client_redirects(
                OpenAI(
                    api_key=api_key,
                    base_url=(
                        f"https://api.cloudflare.com/client/v4/accounts/{account_id}/ai/v1"
                    ),
                    default_headers={"cf-aig-gateway-id": gateway_id},
                    **sdk_transport_options(request_timeout, max_retries),
                )
            )
            response = trace_sdk_call(
                llm_provider, base_url, client.chat.completions.create,
                model=model_name,
                messages=[{"role": "user", "content": prompt}],
            )
            return _extract_chat_completion_text(
                response, llm_provider, credentials=credentials
            )

        if adapter == "azure":
            # Azure OpenAI SDK 使用 `azure_endpoint` 和 `api_version` 生成专用请求地址，
            # 不能继续复用下面普通 OpenAI-compatible 的 `base_url` 初始化逻辑。
            # 这里在 Azure 分支内完成请求并立即返回，避免客户端被后续 fallback
            # 覆盖，导致用户配置的 Azure 凭证通过校验但实际请求没有被使用。
            logger.info(f"requesting azure chat completion, model: {model_name}")
            client = sdk_client = disable_client_redirects(
                AzureOpenAI(
                    api_key=api_key,
                    api_version=api_version,
                    azure_endpoint=base_url,
                    **sdk_transport_options(request_timeout, max_retries),
                )
            )
            return chat_completion(
                client, prompt=prompt, model_name=model_name,
                llm_provider=llm_provider, base_url=base_url,
                credentials=credentials,
            )

        if adapter == "kimi_code":
            # Kimi 订阅（Plus+ 的 Kimi Code 权益）不签发按量 API Key，鉴权由
            # OAuth 设备授权完成：WebUI 引导用户在浏览器里一键确认，本地保存
            # refresh token；access token 15 分钟过期，由 kimi_code_oauth 透明
            # 续期。请求走官方 OpenAI 兼容端点，与按量 API 是两套独立额度。
            from app.services import kimi_code_oauth

            try:
                timeout_seconds = kimi_code_oauth.coerce_timeout(
                    extra_values.get("timeout")
                )
            except ValueError as timeout_error:
                raise ValueError(f"{llm_provider}: {timeout_error}") from None

            deadline = None
            if request_timeout is not None:
                deadline = time.monotonic() + min(timeout_seconds, request_timeout)
            access_token, authorized_region = kimi_code_oauth.get_valid_credentials(
                deadline=deadline
            )
            credentials.append(access_token)
            # 授权区域以凭证为准：token 只对签发它的区域有效。用户在授权后切换
            # API Platform 时，若按界面区域发请求会把中国签发的 token 打到
            # Global 端点（必然 401），因此请求地址优先跟随 token 的签发区域。
            if authorized_region:
                request_base_url = kimi_code_oauth.api_base_url(authorized_region)
                if base_url and authorized_region != kimi_code_oauth.resolve_region(
                    base_url
                ):
                    logger.warning(
                        f"kimi_code: API Platform selection differs from the "
                        f"authorized region; using '{authorized_region}' to match "
                        "the issued token"
                    )
            else:
                # Subscription credentials are scoped to the official region endpoints.
                request_base_url = kimi_code_oauth.api_base_url(
                    kimi_code_oauth.resolve_region(base_url)
                )
            # 模型名留空时默认 kimi-for-coding：订阅权益内的专用编码模型，
            # 避免硬编码的通用模型 id 随权益变化而失效。
            request_model = model_name or "kimi-for-coding"
            logger.info(f"requesting kimi code chat completion, model: {request_model}")
            # Provider 自身的宽松超时在连接测试场景下要收紧到测试预算以内。
            effective_timeout = timeout_seconds
            if deadline is not None:
                effective_timeout = deadline - time.monotonic()
                if effective_timeout <= 0:
                    raise TimeoutError("kimi_code: connection test budget exhausted")
            client = sdk_client = disable_client_redirects(
                OpenAI(
                    api_key=access_token,
                    base_url=request_base_url,
                    timeout=effective_timeout,
                    # 服务端反爬管线要求与 CLI 一致的设备身份头。
                    default_headers=kimi_code_oauth.api_headers(),
                    **sdk_transport_options(None, max_retries),
                )
            )
            response = trace_sdk_call(
                llm_provider, base_url, client.chat.completions.create,
                model=request_model, messages=[{"role": "user", "content": prompt}]
            )
            if response and isinstance(response, ChatCompletion):
                return _extract_chat_completion_text(
                response, llm_provider, credentials=credentials
            )
            raise Exception(
                f'[{llm_provider}] returned an invalid response: "{response}"'
            )

        if adapter == "modelscope":
            content = ""
            client = sdk_client = disable_client_redirects(
                OpenAI(
                    api_key=api_key,
                    base_url=base_url,
                    **sdk_transport_options(request_timeout, max_retries),
                )
            )
            response = sdk_stream = trace_sdk_call(
                llm_provider, base_url, client.chat.completions.create,
                model=model_name,
                messages=[{"role": "user", "content": prompt}],
                extra_body={"enable_thinking": False},
                stream=True,
            )
            if response:
                for chunk in response:
                    if not chunk.choices:
                        continue
                    choice_error = _extract_inband_error(
                        chunk.choices[0], credentials=credentials
                    )
                    if choice_error:
                        raise ValueError(
                            f"[{llm_provider}] returned error response: {choice_error}"
                        )
                    _reject_truncated_response(
                        getattr(chunk.choices[0], "finish_reason", None), llm_provider
                    )
                    delta = chunk.choices[0].delta
                    if delta and delta.content:
                        content += delta.content

                if not content.strip():
                    raise ValueError("Empty content in stream response")

                return _normalize_text_response(content, llm_provider)
            else:
                raise Exception(f"[{llm_provider}] returned an empty response")

        if adapter not in {"openai_compatible", "openai_responses"}:
            raise ValueError(f"{llm_provider}: unsupported LLM adapter '{adapter}'")

        # Provider 声明的固定请求头（如 OpenRouter 应用归属）只用于通用
        # OpenAI-compatible 客户端；没有声明时保持原有的客户端参数不变。
        header_options = {"default_headers": dict(default_headers)} if default_headers else {}
        client = sdk_client = disable_client_redirects(
            OpenAI(
                api_key=api_key,
                base_url=base_url,
                **header_options,
                **sdk_transport_options(request_timeout, max_retries),
            )
        )

        if adapter == "openai_responses":
            return responses_completion(
                client, prompt=prompt, model_name=model_name,
                llm_provider=llm_provider, base_url=base_url,
                credentials=credentials,
            )

        return chat_completion(
            client, prompt=prompt, model_name=model_name,
            llm_provider=llm_provider, base_url=base_url,
            credentials=credentials,
        )
    finally:
        close_transport(sdk_stream, sdk_client)
