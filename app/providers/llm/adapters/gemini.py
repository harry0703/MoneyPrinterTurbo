"""Google GenAI text generation."""

import math

from loguru import logger

from app.providers.llm.response import (
    _normalize_text_response,
    _reject_truncated_response,
)
from app.providers.llm.transport import (
    disable_client_redirects,
    sanitize_error_message,
)
from app.utils.request_logging import trace_sdk_call


def generate(*, prompt, model_name, llm_provider, api_key, base_url, request_timeout, max_retries) -> str:
    from google import genai
    from google.genai import types

    transport = {}
    if base_url:
        transport["base_url"] = base_url
    if request_timeout is not None:
        transport["timeout"] = max(1, math.ceil(request_timeout * 1000))
    if max_retries is not None:
        transport["retry_options"] = types.HttpRetryOptions(
            attempts=max_retries + 1
        )
    http_options = types.HttpOptions(**transport) if transport else None
    generation_config = types.GenerateContentConfig(
        temperature=0.5,
        top_p=1,
        top_k=1,
        max_output_tokens=2048,
        safety_settings=[
            types.SafetySetting(
                category="HARM_CATEGORY_HARASSMENT",
                threshold="BLOCK_ONLY_HIGH",
            ),
            types.SafetySetting(
                category="HARM_CATEGORY_HATE_SPEECH",
                threshold="BLOCK_ONLY_HIGH",
            ),
            types.SafetySetting(
                category="HARM_CATEGORY_SEXUALLY_EXPLICIT",
                threshold="BLOCK_ONLY_HIGH",
            ),
            types.SafetySetting(
                category="HARM_CATEGORY_DANGEROUS_CONTENT",
                threshold="BLOCK_ONLY_HIGH",
            ),
        ],
    )

    try:
        # 新版 google-genai 通过统一 Client 暴露模型服务。上下文管理器
        # 会在请求结束后关闭底层 HTTP 连接，避免频繁生成时积累连接资源。
        with genai.Client(
            api_key=api_key,
            http_options=http_options,
        ) as client:
            disable_client_redirects(client)
            response = trace_sdk_call(
                llm_provider, base_url, client.models.generate_content,
                model=model_name,
                contents=prompt,
                config=generation_config,
            )
        generated_text = response.text
    except (AttributeError, IndexError, ValueError) as e:
        detail = sanitize_error_message(e, credentials=(api_key,))
        logger.warning(f"gemini returned invalid response content: {detail}")
        raise ValueError(f"[{llm_provider}] returned invalid response content")

    # response.text is whatever was written before max_output_tokens.
    candidates = getattr(response, "candidates", None)
    _reject_truncated_response(
        getattr(candidates[0], "finish_reason", None) if candidates else None,
        llm_provider,
    )
    return _normalize_text_response(generated_text, llm_provider)
