"""Shared LLM response validation and JSON/prose truncation policy."""

import re
from contextlib import contextmanager
from contextvars import ContextVar

from app.providers.llm.transport import shorten_error_text


_THINK_BLOCK_RE = re.compile(r"<think\b[^>]*>.*?</think\s*>", re.IGNORECASE | re.DOTALL)
_UNCLOSED_THINK_BLOCK_RE = re.compile(r"<think\b[^>]*>.*$", re.IGNORECASE | re.DOTALL)
_UNOPENED_THINK_BLOCK_RE = re.compile(r"^.*</think\s*>", re.IGNORECASE | re.DOTALL)
# Chat Completions and DashScope report "length", Gemini reports MAX_TOKENS.
_TRUNCATED_FINISH_REASONS = frozenset({"length", "max_tokens"})
# Set while a caller reads its answer as JSON; see _json_answer().
_cut_off_answer_is_parsed = ContextVar("llm_cut_off_answer_is_parsed", default=False)


def _normalize_text_response(content, llm_provider: str) -> str:
    # 不同 LLM SDK 在异常或被拦截场景下，可能返回 None、空字符串，
    # 甚至返回非字符串对象。这里统一做兜底校验，避免后续直接调用
    # `.replace()` 时抛出 `NoneType` 之类的属性错误。
    if content is None:
        raise ValueError(f"[{llm_provider}] returned empty text content")

    if not isinstance(content, str):
        raise TypeError(
            f"[{llm_provider}] returned non-text content: {type(content).__name__}"
        )

    # MiniMax M3、DeepSeek R1 这类 reasoning 模型可能会把内部推理包在
    # `<think>...</think>` 中返回。视频脚本和关键词只需要最终可朗读文本，
    # 如果不在服务层统一清理，WebUI、字幕和配音都会把思考过程当正文处理。
    content = _THINK_BLOCK_RE.sub("", content)
    # DeepSeek R1、QwQ 等模型的对话模板会把起始 `<think>` 放进提示词，
    # vLLM/Ollama 等网关返回的正文只剩 `推理...</think>答案`。成对清理之后
    # 仍残留的闭合标签之前都是推理内容，也不能进入脚本。
    content = _UNOPENED_THINK_BLOCK_RE.sub("", content)
    content = _UNCLOSED_THINK_BLOCK_RE.sub("", content).strip()
    if not content:
        raise ValueError(f"[{llm_provider}] returned empty text content")

    # 前面的 ``strip()`` 已经清理首尾空白。这里必须保留正文中的单换行和
    # 双换行：脚本生成依赖双换行区分段落，字幕处理也会按行读取用户文案。
    return content


def _reject_truncated_response(finish_reason, llm_provider: str) -> None:
    """Fail an answer that the provider stopped at its output token limit.

    Such an answer still carries the text written so far. The Responses adapter
    already refuses an incomplete response; without the same check here the
    cut-off script is narrated, subtitled and rendered as if it were whole.
    """
    if _cut_off_answer_is_parsed.get():
        return
    reason = getattr(finish_reason, "value", finish_reason)
    if isinstance(reason, str) and reason.lower() in _TRUNCATED_FINISH_REASONS:
        raise ValueError(
            f"[{llm_provider}] response was cut off at the output token limit "
            f"(finish_reason={reason})"
        )


@contextmanager
def _json_answer():
    """Hand a cut-off answer to a caller that parses it as JSON.

    A script is prose, so a cut-off one cannot be told from a whole one and is
    refused. Search terms and social metadata are JSON: their parsers already
    refuse a value that is not complete, and a provider can report the limit on
    an answer whose array or object is all there.
    """
    token = _cut_off_answer_is_parsed.set(True)
    try:
        yield
    finally:
        _cut_off_answer_is_parsed.reset(token)


def _response_attr(value, key: str):
    if isinstance(value, dict):
        return value.get(key)
    extra = getattr(value, "model_extra", None)
    if isinstance(extra, dict) and key in extra:
        return extra[key]
    return getattr(value, key, None)


def _format_error_detail(error, *, credentials=()) -> str:
    if isinstance(error, str):
        return shorten_error_text(
            error.strip(), limit=500, credentials=credentials
        )
    if error is None or isinstance(error, (int, float, bool)):
        return ""
    raw_message = (
        _response_attr(error, "message")
        or _response_attr(error, "msg")
        or _response_attr(error, "reason")
    )
    code = _response_attr(error, "code") or _response_attr(error, "type")
    message = raw_message.strip() if isinstance(raw_message, str) else ""
    code_text = str(code).strip() if code not in (None, "") else ""
    if message and code_text and code_text not in message:
        full_text = f"{message} (code={code_text})"
    else:
        full_text = message or code_text
    return shorten_error_text(full_text, limit=500, credentials=credentials)


def _extract_inband_error(
    payload, *, include_status_envelope: bool = False, credentials=()
) -> str:
    """Extract gateway error details returned inside an HTTP 200 payload."""
    detail = _format_error_detail(
        _response_attr(payload, "error"), credentials=credentials
    )
    if detail:
        return detail
    if include_status_envelope:
        code = _response_attr(payload, "code")
        if code not in (None, "", 0, 200, "0", "200"):
            raw_message = _response_attr(payload, "message") or _response_attr(
                payload, "msg"
            )
            if isinstance(raw_message, str) and raw_message.strip():
                return shorten_error_text(
                    f"{raw_message.strip()} (code={code})",
                    limit=500,
                    credentials=credentials,
                )
    return ""


def _extract_chat_completion_text(
    response, llm_provider: str, *, credentials=()
) -> str:
    # OpenAI 兼容接口在异常场景下，可能返回没有 choices、
    # 或者 choices/message/content 为空的响应对象，也可能在 HTTP 200 JSON 中
    # 直接夹带 `error` 或非 200 `code`/`message` 错误包装。
    # 这里优先透出网关返回的真实错误原因，再做结构兜底校验。
    choices = getattr(response, "choices", None)
    error_detail = _extract_inband_error(
        response, include_status_envelope=not choices, credentials=credentials
    )
    if error_detail:
        raise ValueError(f"[{llm_provider}] returned error response: {error_detail}")
    if not choices:
        raise ValueError(f"[{llm_provider}] returned empty choices")

    first_choice = choices[0]
    choice_error = _extract_inband_error(first_choice, credentials=credentials)
    if choice_error:
        raise ValueError(f"[{llm_provider}] returned error response: {choice_error}")
    _reject_truncated_response(
        getattr(first_choice, "finish_reason", None), llm_provider
    )
    message = getattr(first_choice, "message", None)
    if message is None:
        raise ValueError(f"[{llm_provider}] returned empty message")

    content = getattr(message, "content", None)
    if content is None or (isinstance(content, str) and not content.strip()):
        refusal = getattr(message, "refusal", None)
        if isinstance(refusal, str) and refusal.strip():
            sanitized_refusal = shorten_error_text(
                refusal.strip(), limit=500, credentials=credentials
            )
            raise ValueError(
                f"[{llm_provider}] refused the request: {sanitized_refusal}"
            )
    return _normalize_text_response(content, llm_provider)
