"""DashScope text generation."""

from loguru import logger

from app.providers.llm.response import (
    _normalize_text_response,
    _reject_truncated_response,
)
from app.utils.request_logging import trace_sdk_call


def _get_response_field(value, key: str):
    """兼容 dict 和 SDK 响应对象的字段读取。"""
    if isinstance(value, dict):
        return value.get(key)

    try:
        return value[key]
    except (KeyError, TypeError, AttributeError):
        return getattr(value, key, None)


def _extract_qwen_generation_text(response) -> str:
    """
    从 DashScope Generation 响应中提取文本。

    Qwen 使用 `messages` 调用时返回的是 chat 结构：
    `output.choices[0].message.content`；旧 completion 形态才会返回
    `output.text`。这里两个路径都兼容，避免 `output.text` 为 None 时
    继续 `.replace()` 触发不可诊断的 AttributeError。
    """
    output = _get_response_field(response, "output")
    choices = _get_response_field(output, "choices") if output else None
    if choices is not None:
        if not choices:
            logger.warning("Qwen returned an empty choices list")
            raise ValueError("[qwen] returned empty choices")

        first_choice = choices[0]
        _reject_truncated_response(
            _get_response_field(first_choice, "finish_reason"), "qwen"
        )
        message = _get_response_field(first_choice, "message")
        content = _get_response_field(message, "content") if message else None
        if isinstance(content, list):
            # The multimodal endpoint returns content parts: [{"text": "..."}].
            texts = (_get_response_field(part, "text") for part in content)
            content = "".join(text for text in texts if isinstance(text, str))
        if content is not None:
            return _normalize_text_response(content, "qwen")

    if output:
        _reject_truncated_response(_get_response_field(output, "finish_reason"), "qwen")
    text = _get_response_field(output, "text") if output else None
    return _normalize_text_response(text, "qwen")


def _needs_multimodal_endpoint(response) -> bool:
    """Whether DashScope refused the model because it is a multimodal one.

    Text and multimodal models are served by different endpoints. A multimodal
    model such as qwen4-max or qwen3.7-plus on the text endpoint is answered with
    400 InvalidParameter "url error, please check url!", even for a text prompt:
    https://help.aliyun.com/zh/model-studio/error-code
    """
    return (
        _get_response_field(response, "status_code") == 400
        and _get_response_field(response, "code") == "InvalidParameter"
        and "url error" in str(_get_response_field(response, "message")).lower()
    )


def generate(*, prompt, model_name, llm_provider, api_key, base_url, request_timeout) -> str:
    import dashscope
    from dashscope.api_entities.dashscope_response import GenerationResponse

    # DashScope consumes request_timeout as transport metadata; using
    # timeout instead would forward it in the model request payload.
    transport = (
        {"request_timeout": request_timeout}
        if request_timeout is not None else {}
    )
    response = trace_sdk_call(
        llm_provider, base_url, dashscope.Generation.call,
        model=model_name,
        messages=[{"role": "user", "content": prompt}],
        api_key=api_key,
        **transport,
    )
    response_type = GenerationResponse
    if _needs_multimodal_endpoint(response):
        from dashscope.api_entities.dashscope_response import (
            MultiModalConversationResponse,
        )

        logger.info(f"{model_name} is not on the text endpoint, trying multimodal")
        response = trace_sdk_call(
            llm_provider, base_url, dashscope.MultiModalConversation.call,
            model=model_name,
            messages=[{"role": "user", "content": [{"text": prompt}]}],
            result_format="message",
            api_key=api_key,
            **transport,
        )
        response_type = MultiModalConversationResponse
    if response:
        if isinstance(response, response_type):
            status_code = response.status_code
            if status_code != 200:
                raise Exception(
                    f'[{llm_provider}] returned an error response: "{response}"'
                )

            return _extract_qwen_generation_text(response)
        else:
            raise Exception(
                f'[{llm_provider}] returned an invalid response: "{response}"'
            )
    else:
        raise Exception(f"[{llm_provider}] returned an empty response")
