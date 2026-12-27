"""Shared LLM response validation and JSON/prose truncation policy."""

import re
from contextlib import contextmanager
from contextvars import ContextVar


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


def _extract_chat_completion_text(response, llm_provider: str) -> str:
    # OpenAI 兼容接口在异常场景下，可能返回没有 choices、
    # 或者 choices/message/content 为空的响应对象。
    # 这里统一做结构校验，避免出现 `NoneType is not subscriptable`
    # 这类底层属性访问错误。
    choices = getattr(response, "choices", None)
    if not choices:
        raise ValueError(f"[{llm_provider}] returned empty choices")

    first_choice = choices[0]
    _reject_truncated_response(
        getattr(first_choice, "finish_reason", None), llm_provider
    )
    message = getattr(first_choice, "message", None)
    if message is None:
        raise ValueError(f"[{llm_provider}] returned empty message")

    content = getattr(message, "content", None)
    return _normalize_text_response(content, llm_provider)
