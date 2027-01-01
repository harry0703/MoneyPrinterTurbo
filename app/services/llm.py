import json
import logging
import re
import unicodedata
from time import perf_counter
from typing import List, Literal

from loguru import logger
from openai import APIStatusError

from app.config import config
from app.models.llm_provider import DEFAULT_LLM_PROVIDER_ID, get_llm_provider
from app.providers.llm.adapters import claude_code, gemini, litellm, qwen
from app.providers.llm.adapters import openai as openai_adapter
from app.providers.llm.response import (
    _json_answer,
    _normalize_text_response,
)
from app.providers.llm.transport import coerce_subscription_timeout, sanitize_error_message
from app.utils import utils

_max_retries = 5
MIN_SCRIPT_PARAGRAPH_NUMBER = 1
MAX_SCRIPT_PARAGRAPH_NUMBER = 10
MAX_SCRIPT_PROMPT_LENGTH = 2000
MAX_SCRIPT_SYSTEM_PROMPT_LENGTH = 8000
# “测试模型链接”只发送一条极小请求。OpenAI SDK 默认 600 秒超时并自动重试
# 2 次，端点不可达（代理、防火墙或 DNS 故障）时，测试按钮会先长时间挂起，
# 最后只留下一句 "Request timed out."（见 issue #1642）。这里给连接测试一个
# 有界的短超时并禁用 SDK 重试，让失败快速、可诊断；正式的脚本生成链路保持
# SDK 默认行为不变，避免误伤慢速推理模型和本地 Ollama 冷启动。
LLM_CONNECTION_TEST_TIMEOUT_SECONDS = 30.0
LLM_CONNECTION_TEST_MAX_RETRIES = 0
# 这些片段来自 OpenAI SDK 的 APITimeoutError / APIConnectionError 以及
# httpx 的底层连接异常文案；命中任意一个即按“端点不可达”处理。
_CONNECTION_FAILURE_MARKERS = (
    "timed out",
    "timeout",
    "connection error",
    "connection refused",
    "connection reset",
    "connection aborted",
    "failed to connect",
)
_BILLING_QUOTA_ERROR_CODES = ("insufficient_user_quota", "enterprise_member_budget_exhausted")


class _NonRetryableLLMFailure(str):
    """保留错误文本的调用约定，同时让脚本生成识别重试无法解决的失败。"""


DEFAULT_SCRIPT_SYSTEM_PROMPT = """
# Role: Video Script Generator

## Goals:
Generate a script for a video, depending on the subject of the video.

## Constrains:
1. the script is to be returned as a string with the specified number of paragraphs.
2. do not under any circumstance reference this prompt in your response.
3. get straight to the point, don't start with unnecessary things like, "welcome to this video".
4. you must not include any type of markdown or formatting in the script, never use a title.
5. only return the raw content of the script.
6. do not include "voiceover", "narrator" or similar indicators of what should be spoken at the beginning of each paragraph or line.
7. you must not mention the prompt, or anything about the script itself. also, never talk about the amount of paragraphs or lines. just write the script.
8. respond in the same language as the video subject.
""".strip()


def _resolve_provider_field_value(raw_value, default_value):
    """
    只有「未配置」时才回退到 Registry 默认值。

    之前用 `raw or default_value`，会把 0 和 false 这类合法取值也当成未配置
    替换掉：`claude_code_timeout = 0` 被静默改成 300，而 `"0"` 却报错。默认值
    只在 None 或空白字符串时生效，配置校验才能对所有写法保持一致。
    """
    if raw_value is None:
        return default_value
    if isinstance(raw_value, str) and not raw_value.strip():
        return default_value
    return raw_value


def _explain_connection_test_failure(error_message: str) -> str:
    """为超时/连接类失败补充排查方向，而不是只显示一句 SDK 原始文案。

    issue #1642 中用户的 API 本身可用，失败原因是本机到端点的链路问题
    （代理、防火墙或 DNS），但 "Request timed out." 没有指向任何可能原因。
    其它错误（鉴权、配额等）保持原文返回。
    """
    normalized = (error_message or "").lower()
    if not any(marker in normalized for marker in _CONNECTION_FAILURE_MARKERS):
        return error_message
    return (
        f"{error_message} (the request did not complete within "
        f"{LLM_CONNECTION_TEST_TIMEOUT_SECONDS:.0f}s). Please check that the "
        "configured base URL is reachable from this machine, and that no proxy "
        "or firewall is blocking the request."
    )


def _generate_response(
    prompt: str,
    app_config=None,
    request_timeout: float | None = None,
    max_retries: int | None = None,
) -> str:
    credentials = []
    provider = None
    try:
        # WebUI 在视频生成期间允许用户准备下一条文案。调用方可以传入提交瞬间
        # 的配置快照，确保模型请求重试期间不会因为后台任务结束并应用新配置，
        # 而切换到另一个 Provider、Base URL 或模型。
        runtime_app_config = app_config if app_config is not None else config.app
        llm_provider = str(
            runtime_app_config.get("llm_provider", DEFAULT_LLM_PROVIDER_ID)
        ).lower()
        provider = get_llm_provider(llm_provider)
        if provider is None:
            raise ValueError(f"{llm_provider}: unsupported llm provider")

        logger.info(f"llm provider: {llm_provider}")
        # TOML supports many value types. A malformed saved override must not
        # redirect a real request (potentially with credentials) to a default.
        def configured_text(suffix):
            key = provider.config_key(suffix)
            value = runtime_app_config.get(key)
            if value is None:
                return ""
            if not isinstance(value, str):
                raise ValueError(f"{llm_provider}: {key} must be a string")
            return value

        api_key = configured_text("api_key").strip()
        credentials.append(api_key)
        configured_model = configured_text("model_name")
        model_name = provider.resolve_model_name(
            configured_model, configured_text("base_url")
        )
        if configured_model and model_name != configured_model:
            logger.warning(
                f"{llm_provider} model '{configured_model}' is deprecated, "
                f"fallback to '{model_name}'"
            )
        configured_base_url = configured_text("base_url")
        base_url = provider.resolve_base_url(configured_base_url)
        if configured_base_url and configured_base_url.strip().rstrip("/") in {
            url.rstrip("/") for url in provider.deprecated_base_urls
        }:
            logger.warning(
                f"{llm_provider} base URL '{configured_base_url}' is deprecated, "
                f"fallback to '{base_url}'"
            )
        adapter = provider.adapter
        api_version = ""

        # Ollama 的默认地址依赖当前是否运行在容器中，无法作为静态 Registry
        # 值保存；Registry 仍负责模型和必填规则，运行环境差异在这里解析。
        if llm_provider == "ollama":
            api_key = "ollama"
            if not base_url:
                base_url = config.get_default_ollama_base_url()

        if adapter == "azure":
            api_version = runtime_app_config.get(
                provider.config_key("api_version"), "2024-02-15-preview"
            )

        extra_values = {
            field.config_suffix: _resolve_provider_field_value(
                runtime_app_config.get(provider.config_key(field.config_suffix)),
                field.default_value,
            )
            for field in provider.extra_fields
        }

        if provider.requires_api_key and not api_key:
            raise ValueError(
                f"{llm_provider}: api_key is not set, please set it in the config.toml file."
            )
        if provider.requires_model_name and not model_name:
            raise ValueError(
                f"{llm_provider}: model_name is not set, please set it in the config.toml file."
            )
        if provider.requires_base_url and not base_url:
            raise ValueError(
                f"{llm_provider}: base_url is not set, please set it in the config.toml file."
            )

        for field in provider.extra_fields:
            if field.required and not extra_values[field.config_suffix]:
                raise ValueError(
                    f"{llm_provider}: {field.config_suffix} is not set, "
                    "please set it in the config.toml file."
                )

        if adapter == "qwen":
            return qwen.generate(
                prompt=prompt, model_name=model_name, llm_provider=llm_provider,
                api_key=api_key, base_url=base_url, request_timeout=request_timeout,
            )

        if adapter == "gemini":
            return gemini.generate(
                prompt=prompt, model_name=model_name, llm_provider=llm_provider,
                api_key=api_key, base_url=base_url, request_timeout=request_timeout,
                max_retries=max_retries,
            )

        if adapter == "litellm":
            return litellm.generate(
                prompt=prompt, model_name=model_name, llm_provider=llm_provider,
                base_url=base_url, request_timeout=request_timeout,
                max_retries=max_retries,
            )

        if adapter in {"openai_codex", "openai_chatgpt"}:
            if adapter == "openai_chatgpt":
                from app.services import chatgpt_oauth as subscription_provider
            else:
                from app.services import codex_oauth as subscription_provider

            timeout_seconds = coerce_subscription_timeout(
                extra_values.get("timeout"), provider.config_key("timeout")
            )
            if request_timeout is not None:
                timeout_seconds = min(timeout_seconds, request_timeout)
            return _normalize_text_response(
                subscription_provider.generate_text(prompt, model_name, timeout_seconds),
                llm_provider,
            )

        if adapter == "claude_code":
            return claude_code.generate(
                prompt=prompt, model_name=model_name, llm_provider=llm_provider,
                provider=provider, extra_values=extra_values,
                request_timeout=request_timeout,
            )

        if adapter in openai_adapter.ADAPTERS:
            return openai_adapter.generate(
                adapter=adapter, prompt=prompt, model_name=model_name,
                llm_provider=llm_provider, api_key=api_key, base_url=base_url,
                api_version=api_version, extra_values=extra_values,
                request_timeout=request_timeout, max_retries=max_retries,
                credentials=credentials,
                default_headers=provider.request_headers_for(base_url),
            )

        raise ValueError(f"{llm_provider}: unsupported LLM adapter '{adapter}'")

    except Exception as e:
        error_response = f"Error: {sanitize_error_message(e, credentials=credentials)}"
        # 保留通用余额判断，令牌权限等拒绝原因按各服务商的错误码识别。
        if isinstance(e, APIStatusError) and (
            e.status_code == 402
            or (e.status_code == 403 and e.code in _BILLING_QUOTA_ERROR_CODES)
            or (provider is not None and (e.status_code, e.code) in provider.non_retryable_errors)
        ):
            return _NonRetryableLLMFailure(error_response)
        return error_response


def test_connection(app_config=None) -> tuple[bool, str, float]:
    """
    使用当前 Provider 配置发起一次最小请求，验证实际生成链路是否可用。

    连接测试直接复用 `_generate_response()`，因此会覆盖 API Key、Base URL、
    模型名称和 Provider 专用字段，但不会进入脚本生成的重试逻辑，也不会发送
    用户的视频主题或文案。请求使用有界的短超时并禁用 SDK 自动重试：端点
    不可达（代理、防火墙或 DNS 故障）时快速失败，并附上排查方向，而不是
    挂起数分钟后只留下 "Request timed out."（issue #1642）。返回值依次为
    成功状态、错误信息和请求耗时。
    """
    started_at = perf_counter()
    response = _generate_response(
        prompt="Reply with exactly: OK",
        **({"app_config": app_config} if app_config is not None else {}),
        request_timeout=LLM_CONNECTION_TEST_TIMEOUT_SECONDS,
        max_retries=LLM_CONNECTION_TEST_MAX_RETRIES,
    )
    elapsed = perf_counter() - started_at

    if not response:
        error_message = "LLM returned an empty response"
        logger.warning(f"llm connection test failed: {error_message}")
        return False, error_message, elapsed

    if response.startswith("Error:"):
        error_message = _explain_connection_test_failure(
            response.removeprefix("Error:").strip()
        )
        logger.warning(f"llm connection test failed: {error_message}")
        return False, error_message, elapsed

    logger.info(f"llm connection test succeeded, elapsed: {elapsed:.2f}s")
    return True, "", elapsed


def _limit_script_text(text: str | None, max_length: int, field_name: str) -> str:
    value = (text or "").strip()
    if len(value) <= max_length:
        return value

    # API 层已经用 Pydantic 做长度校验；这里继续兜底，是为了保护
    # WebUI 或内部服务直接调用 generate_script 时不会把超长提示词发送给模型，
    # 避免 token 成本异常和请求失败。
    logger.warning(
        f"{field_name} is too long and will be truncated to {max_length} characters."
    )
    return value[:max_length]


def _normalize_script_paragraph_number(paragraph_number: int | None) -> int:
    try:
        value = int(paragraph_number or MIN_SCRIPT_PARAGRAPH_NUMBER)
    except (TypeError, ValueError):
        value = MIN_SCRIPT_PARAGRAPH_NUMBER

    if value < MIN_SCRIPT_PARAGRAPH_NUMBER or value > MAX_SCRIPT_PARAGRAPH_NUMBER:
        # WebUI 和 API 都会限制范围；这里兜底处理内部调用，避免异常参数直接扩大
        # LLM 生成成本或生成空结果。
        logger.warning(
            f"script paragraph_number is out of range and will be clamped: {value}"
        )
        return max(MIN_SCRIPT_PARAGRAPH_NUMBER, min(value, MAX_SCRIPT_PARAGRAPH_NUMBER))

    return value


def build_script_prompt(
    video_subject: str,
    language: str = "",
    paragraph_number: int = 1,
    video_script_prompt: str = "",
    custom_system_prompt: str = "",
) -> str:
    paragraph_number = _normalize_script_paragraph_number(paragraph_number)
    video_script_prompt = _limit_script_text(
        video_script_prompt, MAX_SCRIPT_PROMPT_LENGTH, "video_script_prompt"
    )
    custom_system_prompt = _limit_script_text(
        custom_system_prompt, MAX_SCRIPT_SYSTEM_PROMPT_LENGTH, "custom_system_prompt"
    )

    # 将“脚本生成规则”和“运行时上下文”分开拼接。这样高级用户即使覆盖默认
    # system prompt，也不会漏掉视频主题、语言、段落数这些每次生成都必须带上的参数。
    prompt = custom_system_prompt or DEFAULT_SCRIPT_SYSTEM_PROMPT
    prompt += f"""

# Initialization:
- video subject: {video_subject}
- number of paragraphs: {paragraph_number}
""".rstrip()
    if language:
        prompt += f"\n- language: {language}"
    if video_script_prompt:
        prompt += f"""

# Additional User Requirements:
{video_script_prompt}
""".rstrip()

    return prompt


# A note in brackets, such as "[Scene: beach]", "(about 4 euros)" or "（镜头切换）". Each
# one ends at its own closing bracket, so the text between two notes stays, and may hold
# another pair of the same kind. Without a match for that, the first closing bracket ends it.
_BRACKETED_NOTE = re.compile(
    "|".join(
        rf"{opening}(?:[^{opening}{closing}\n]|{opening}[^{opening}{closing}\n]*{closing})*{closing}"
        rf"|{opening}.*?{closing}"
        for opening, closing in (
            (r"\[", r"\]"),
            (r"\(", r"\)"),
            ("【", "】"),
            ("（", "）"),
        )
    )
)


# Fullwidth brackets often hold narration, such as "（含税）" or "【人工智能】", so only a clear
# stage direction goes: an exact cue ("（镜头切换）") or a label with its text ("【画面：海滩】").
_FULLWIDTH_CUE = re.compile(
    r"(?:镜头|画面|场景|字幕|旁白|画外音|音效|(?:背景)?音乐|BGM)\s*[一二三四五六七八九十\d]*\s*[:：].+"
    r"|(?:镜头|画面|场景|音效|(?:背景)?音乐|BGM)"
    r"(?:切换|切到|切至|切回|转到|转向|拉近|拉远|推近|淡入|淡出|渐入|渐出|渐暗|渐亮|渐弱|渐强|渐起|响起)"
)
# Short labels and numbered shots can also be part of the sentence.
_FULLWIDTH_LABEL = re.compile(
    r"开场白?|片头|片尾|转场|旁白|画外音|背景音乐|BGM|オープニング|エンディング|ナレーション"
    r"|(?:镜头|画面|场景)\s*[一二三四五六七八九十\d]+"
)
_FULLWIDTH_NARRATION_CONTINUATION = re.compile(r"[ \t]*(?:是|的|指|叫)")

# What follows a note and belongs to the word before it. A "." or "," can also start a value
# such as ".99", which keeps its space.
_CLOSES_GAP = re.compile(
    r"\s|$|[,.](?!\w)|[;:!?…%)\]}»”’、。，；：！？）】」』]|[\"'](?=[\s,.;:!?)\]}]|$)"
)


def _is_stage_direction(note: str, before: str, after: str) -> bool:
    if note[0] not in "【（" or utils.PAUSE_TAG_PATTERN.fullmatch(note):
        return True
    if _FULLWIDTH_CUE.fullmatch(note, 1, len(note) - 1):
        return True
    between_sentences = not before or before[-1] in "\n。！？!?….”」』】）"
    return (
        between_sentences
        and not _FULLWIDTH_NARRATION_CONTINUATION.match(after)
        and bool(_FULLWIDTH_LABEL.fullmatch(note, 1, len(note) - 1))
    )


def _remove_bracketed_notes(text: str, keep_pause_tags: bool = False) -> str:
    """Remove notes in brackets together with the gap that each of them leaves."""
    # The last note goes first, so the text behind a note is always final.
    for note in reversed(list(_BRACKETED_NOTE.finditer(text))):
        before, after = text[: note.start()].rstrip(" \t"), text[note.end() :]
        if keep_pause_tags and utils.PAUSE_TAG_PATTERN.fullmatch(note.group()):
            continue
        if not _is_stage_direction(note.group(), before, after):
            continue
        if not before or before.endswith("\n"):
            after = after.lstrip(" \t")
        elif len(before) < note.start() and not _CLOSES_GAP.match(after):
            # "Please [whisper]listen": the space before the note separates two words.
            before += " "
        text = before + after
    return text


def generate_script(
    video_subject: str,
    language: str = "",
    paragraph_number: int = 1,
    video_script_prompt: str = "",
    custom_system_prompt: str = "",
    app_config=None,
) -> str:
    paragraph_number = _normalize_script_paragraph_number(paragraph_number)
    video_script_prompt = _limit_script_text(
        video_script_prompt, MAX_SCRIPT_PROMPT_LENGTH, "video_script_prompt"
    )
    custom_system_prompt = _limit_script_text(
        custom_system_prompt, MAX_SCRIPT_SYSTEM_PROMPT_LENGTH, "custom_system_prompt"
    )
    prompt = build_script_prompt(
        video_subject=video_subject,
        language=language,
        paragraph_number=paragraph_number,
        video_script_prompt=video_script_prompt,
        custom_system_prompt=custom_system_prompt,
    )
    final_script = ""
    logger.info(
        "generating video script: "
        f"subject={video_subject}, paragraph_number={paragraph_number}, "
        f"has_custom_prompt={bool(video_script_prompt.strip())}, "
        f"has_custom_system_prompt={bool(custom_system_prompt.strip())}"
    )

    # A prompt that shows a pause tag, such as "[pause: 2s]", asks for them in the script.
    keep_pause_tags = utils.has_pause_tags(
        f"{video_script_prompt}\n{custom_system_prompt}"
    )

    def format_response(response):
        # Clean the script
        # Remove emphasis and heading markers without changing inline names
        # or musical notes such as C#, F# and G#.
        response = response.replace("*", "")
        response = re.sub(
            r"(?m)^[ \t]{0,3}#{1,6}[ \t]+(.*?)[ \t]*$",
            lambda match: re.sub(r"[ \t]+#+[ \t]*$", "", match.group(1)),
            response,
        )

        # Link labels are narration; discard destinations before stripping
        # bracketed stage directions. Common parenthesized URL components fit.
        response = re.sub(
            r"\[([^\]\n]+)\]\((?:[^()\n]|\([^()\n]*\))*\)",
            lambda match: match.group(1),
            response,
        )

        # Remove stage directions and other notes in brackets.
        response = _remove_bracketed_notes(response, keep_pause_tags)

        # Split the script into paragraphs
        paragraphs = response.split("\n\n")

        # Select the specified number of paragraphs
        # selected_paragraphs = paragraphs[:paragraph_number]

        # Join the selected paragraphs into a single string
        return "\n\n".join(paragraphs)

    for i in range(_max_retries):
        try:
            if app_config is None:
                response = _generate_response(prompt=prompt)
            else:
                response = _generate_response(prompt=prompt, app_config=app_config)
            if isinstance(response, _NonRetryableLLMFailure):
                logger.error(f"failed to generate script: {response}")
                return ""
            if isinstance(response, str) and response.startswith("Error: "):
                # _generate_response returns provider failures as text. Passing
                # that text through would make the task treat it as narration.
                raise ValueError(response)
            if response:
                candidate = format_response(_strip_code_fence(response)).strip()
            else:
                logging.error("gpt returned an empty response")
                candidate = ""

            # Some upstream providers may return quota errors as plain text.
            if candidate and "当日额度已消耗完" in candidate:
                raise ValueError(candidate)

            if candidate:
                final_script = candidate
                break
        except Exception as e:
            logger.error(f"failed to generate script: {e}")

        if i < _max_retries - 1:
            logger.warning(f"failed to generate video script, trying again... {i + 1}")
    if not final_script:
        logger.error("failed to generate video script after retries")
    else:
        logger.success(f"completed: \n{final_script}")
    return final_script.strip()


def _strip_code_fence(text: str) -> str:
    """Strip a surrounding markdown code fence from an LLM response.

    Non-OpenAI providers (Claude, Gemini, …) frequently wrap JSON output in a
    ```json … ``` fence even when asked to return raw JSON. Removing it lets the
    first json.loads() succeed instead of falling through to the regex recovery
    path (and spuriously logging a warning). Mirrors the DOTALL handling already
    used in _parse_social_metadata().
    """
    t = (text or "").strip()
    if t.startswith("```"):
        t = re.sub(r"^```[a-zA-Z0-9]*\s*", "", t)
        t = re.sub(r"\s*```$", "", t)
    return t.strip()


def _extract_embedded_json(text: str, opening: str):
    """Decode one complete JSON value without absorbing later prose/examples."""
    decoder = json.JSONDecoder()
    for index, character in enumerate(text or ""):
        if character != opening:
            continue
        try:
            value, _end = decoder.raw_decode(text[index:])
        except json.JSONDecodeError:
            continue
        return value
    raise ValueError("response contains no complete JSON value")


def generate_terms(
    video_subject: str,
    video_script: str,
    amount: int = 5,
    match_script_order: bool = False,
    app_config=None,
    *,
    keyword_language: Literal["en", "zh"] = "en",
    split_commas: bool = False,
) -> List[str]:
    """Split English terms for comma-separated fields only; list entries can be paid prompts."""
    video_script = utils.remove_pause_tags(video_script or "").strip()
    if match_script_order:
        goal = (
            f"Generate {amount} chronological stock-video search terms that follow "
            "the order of topics in the video script."
        )
        ordering_rule = (
            "6. keep the terms in the same order as the script narration; "
            "earlier terms must describe earlier visual moments."
        )
        # 有序关键词模式下，示例数量要和 amount 保持一致，避免模型被固定
        # 的 4 个示例误导，导致长文案只返回少量关键词，影响素材覆盖度。
        example_terms = [
            "opening visual topic",
            *[f"script visual topic {index}" for index in range(2, max(amount, 1))],
            "final visual topic",
        ]
        output_example = json.dumps(example_terms[:amount], ensure_ascii=False)
    else:
        goal = (
            f"Generate {amount} search terms for stock videos, depending on the "
            "subject of a video."
        )
        ordering_rule = ""
        output_example = (
            '["search term 1", "search term 2", "search term 3",'
            '"search term 4", "search term 5"]'
        )

    term_rule = (
        "each search term should consist of 1-3 words, "
        "always add the main subject of the video."
    )
    language_rule = "reply with english search terms only."
    language_reminder = (
        "Please note that you must use English for generating video search terms; "
        "Chinese is not accepted."
    )
    if keyword_language == "zh":
        term_rule = (
            "每个关键词用简短的中文短语描述一个素材库里可检索的画面，"
            "提取人物、物体、动作或场景。避开抽象概念和重复画面，"
            "在数量限制内覆盖文案开头、中段和结尾的代表场景。"
        )
        language_rule = "每个关键词都必须包含简体中文，可保留 AI 等常用缩写。"
        language_reminder = ""
        output_example = json.dumps(
            [
                "海边日出",
                "渔船出港",
                "渔船撒网",
                "渔网收鱼",
                "海鲜市场",
                "厨师切鱼",
                "烤鱼特写",
                "港口夜景",
            ][:amount],
            ensure_ascii=False,
        )

    prompt = f"""
# Role: Video Search Terms Generator

## Goals:
{goal}

## Constrains:
1. the search terms are to be returned as a json-array of strings.
2. {term_rule}
3. you must only return the json-array of strings. you must not return anything else. you must not return the script.
4. the search terms must be related to the subject of the video.
5. {language_rule}
{ordering_rule}

## Output Example:
{output_example}

## Context:
### Video Subject
{video_subject}

### Video Script
{video_script}

{language_reminder}
""".strip()

    logger.info(f"subject: {video_subject}, match_script_order: {match_script_order}")

    search_terms = []
    response = ""
    for i in range(_max_retries):
        search_terms = []
        try:
            with _json_answer():
                if app_config is None:
                    response = _generate_response(prompt)
                else:
                    response = _generate_response(prompt, app_config=app_config)
            if response.startswith("Error: "):
                # generate_terms 的公开返回类型是 List[str]。如果把 Provider 的
                # 错误文案原样返回，下游只做空值判断时会把非空字符串误认为成功，
                # 素材下载循环还会按字符遍历错误文案，产生无意义的外部请求。
                # 这里统一返回空列表，让任务编排层在真实故障位置立即结束任务。
                logger.error(f"failed to generate video terms: {response}")
                return []
            search_terms = json.loads(_strip_code_fence(response))
        except Exception as e:
            logger.warning(f"failed to generate video terms: {str(e)}")
            if response:
                try:
                    search_terms = _extract_embedded_json(response, "[")
                except ValueError as e:
                    logger.warning(f"failed to generate video terms: {str(e)}")

        # Apply the same contract to direct JSON and prose-wrapped recovery.
        # Otherwise a nonempty array of numbers or objects reaches material search.
        if not isinstance(search_terms, list) or not all(
            isinstance(term, str) for term in search_terms
        ):
            logger.error("response is not a list of strings.")
            search_terms = []

        # The model may ignore the requested count or return blank strings.
        # Enforce the prompt contract before material providers are contacted;
        # repeated topics remain meaningful in chronological mode.
        if keyword_language == "zh" or split_commas:
            search_terms = utils.split_comma_separated_terms(", ".join(search_terms))[:amount]
        else:
            search_terms = [
                term.strip() for term in search_terms if utils.split_comma_separated_terms(term)
            ][:amount]
        if keyword_language == "zh" and not all(map(utils.contains_han, search_terms)):
            logger.warning("some video search terms did not contain Chinese characters")
            search_terms = []
        if search_terms:
            break
        if i < _max_retries - 1:
            logger.warning(f"failed to generate video terms, trying again... {i + 1}")

    logger.success(f"completed: \n{search_terms}")
    return search_terms


# =============================================================================
# Social publishing metadata
#
# 根据视频主题和脚本生成发布到短视频平台时常用的 title、caption 和 hashtags。
# 这块能力只复用现有 LLM provider，不接入任何外部发布服务，也不影响视频生成主链路。
# =============================================================================

# 不同平台的文案长度和 hashtag 数量偏好不同。这里使用保守上限，避免模型返回
# 过长内容后调用方还需要二次裁剪。
SOCIAL_PLATFORMS = {
    "tiktok": {"title_max": 100, "caption_max": 2200, "hashtag_count": 5},
    "youtube_shorts": {"title_max": 100, "caption_max": 5000, "hashtag_count": 3},
    "instagram_reels": {"title_max": 125, "caption_max": 2200, "hashtag_count": 8},
    "facebook_reels": {"title_max": 125, "caption_max": 2200, "hashtag_count": 5},
}
DEFAULT_SOCIAL_PLATFORM = "tiktok"
DEFAULT_SOCIAL_LANGUAGE = "auto"
MAX_SOCIAL_SUBJECT_LENGTH = 500
MAX_SOCIAL_SCRIPT_LENGTH = 8000
MAX_SOCIAL_LANGUAGE_LENGTH = 64

SOCIAL_PLATFORM_LABELS = {
    "tiktok": "TikTok",
    "youtube_shorts": "YouTube Shorts",
    "instagram_reels": "Instagram Reels",
    "facebook_reels": "Facebook Reels",
}

# LLM 不可用时的通用兜底标签。这里故意不绑定某个国家或语种，保证 API
# 对中文、英文、越南语等不同场景都能返回可用结构。
DEFAULT_SOCIAL_HASHTAGS = [
    "#shorts",
    "#viral",
    "#trending",
    "#fyp",
    "#video",
    "#reels",
    "#creator",
    "#content",
]


def _resolve_social_platform(platform: str | None) -> str:
    value = (platform or "").strip().lower()
    return value if value in SOCIAL_PLATFORMS else DEFAULT_SOCIAL_PLATFORM


def _normalize_social_language(language: str | None) -> str:
    value = (language or DEFAULT_SOCIAL_LANGUAGE).strip()
    if len(value) > MAX_SOCIAL_LANGUAGE_LENGTH:
        logger.warning(
            "social metadata language is too long and will be truncated to "
            f"{MAX_SOCIAL_LANGUAGE_LENGTH} characters."
        )
        value = value[:MAX_SOCIAL_LANGUAGE_LENGTH]
    return value or DEFAULT_SOCIAL_LANGUAGE


def _limit_social_text(text: str | None, max_length: int, field_name: str) -> str:
    value = (text or "").strip()
    if len(value) <= max_length:
        return value

    # API 层会限制长度；这里继续兜底，是为了保护内部调用或未来 WebUI
    # 直接调用时不会把超长内容发送给模型，避免 token 成本异常。
    logger.warning(
        f"{field_name} is too long and will be truncated to {max_length} characters."
    )
    return value[:max_length]


def _social_language_instruction(language: str | None) -> str:
    language = _normalize_social_language(language)
    if language.lower() == DEFAULT_SOCIAL_LANGUAGE:
        return (
            "Use the same language as the video subject and script. If the subject "
            "and script use different languages, prefer the script language."
        )

    return f'Write "title" and "caption" in this language: {language}.'


def _clamp_text(text, max_length: int) -> str:
    value = ("" if text is None else str(text)).strip()
    # The text is published as it is, so it must not end inside a word.
    return utils.cut_at_word(value, max_length) if max_length else value


def _normalize_hashtags(raw, count: int) -> List[str]:
    """
    将 LLM 返回的 hashtag 统一整理成 `#tag` 格式。

    LLM 可能返回字符串、数组、带空格的词组、重复标签或包含标点的内容。
    这里集中清洗，可以让接口响应结构稳定，也避免平台发布时出现空标签、
    重复标签或不符合常见格式的 hashtag。
    """
    if isinstance(raw, str):
        # CJK text separates tags with ，、； and no spaces; # starts a new tag.
        candidates = re.split(r"[\s,，、;；#]+", raw)
    elif isinstance(raw, (list, tuple)):
        # 数组里的每一项视为一个完整标签，因此 "du lich" 会变成
        # "#dulich"，而不是拆成两个标签。
        candidates = [str(entry) for entry in raw]
    else:
        candidates = []

    seen = set()
    result: List[str] = []
    for item in candidates:
        # 印地语、泰语等依赖组合符，不能像 \w 那样直接删除。但组合符必须
        # 附着于保留的字符；emoji 被删除后，其变体选择符也应丢弃，否则
        # #☕️ 会留下只有不可见字符的标签，#coffee☕️ 也无法与 #coffee 去重。
        # 数字本身会保留，因此还需清理 emoji 展示选择符和键帽组合符，
        # 让 #1️⃣ 与 #1 一致；其它语言组合符和 CJK 字形变体仍按附着规则保留。
        characters = []
        can_attach_mark = False
        for character in item:
            if character in {"\ufe0e", "\ufe0f", "\u20e3"}:
                can_attach_mark = False
            elif character.isalnum() or character == "_":
                characters.append(character)
                can_attach_mark = True
            elif can_attach_mark and unicodedata.category(character).startswith("M"):
                characters.append(character)
            else:
                can_attach_mark = False
        tag = "".join(characters)
        if not tag:
            continue
        key = unicodedata.normalize("NFC", tag.lower())
        if key in seen:
            continue
        seen.add(key)
        result.append(f"#{tag}")
        if count and len(result) >= count:
            break
    return result


def build_social_metadata_prompt(
    video_subject: str,
    video_script: str = "",
    language: str = DEFAULT_SOCIAL_LANGUAGE,
    platform: str = DEFAULT_SOCIAL_PLATFORM,
) -> str:
    video_subject = _limit_social_text(
        video_subject, MAX_SOCIAL_SUBJECT_LENGTH, "video_subject"
    )
    video_script = _limit_social_text(
        video_script, MAX_SOCIAL_SCRIPT_LENGTH, "video_script"
    )
    platform = _resolve_social_platform(platform)
    spec = SOCIAL_PLATFORMS[platform]
    label = SOCIAL_PLATFORM_LABELS.get(platform, platform)
    language_instruction = _social_language_instruction(language)

    prompt = f"""
# Role: Short-Video Social Media Copywriter

## Goal
Write engaging publishing metadata for a short video that will be posted on {label}.

## Constraints
1. Respond ONLY with a single valid minified JSON object. No markdown, no code fences, no commentary.
2. The JSON must contain exactly these keys: "title", "caption", "hashtags".
3. "title": a catchy hook, at most {spec["title_max"]} characters.
4. "caption": an engaging description that ends with a call to action, at most {spec["caption_max"]} characters. Do not put hashtags inside the caption.
5. "hashtags": a JSON array of exactly {spec["hashtag_count"]} strings. Each must start with "#", contain no spaces, and be relevant to the topic and to {label}.
6. {language_instruction}

## Output Example
{{"title":"...","caption":"...","hashtags":["#example","#video"]}}

## Context
### Video Subject
{video_subject}

### Video Script
{video_script}
""".strip()
    return prompt


def _parse_social_metadata(response: str, platform: str) -> dict:
    spec = SOCIAL_PLATFORMS[_resolve_social_platform(platform)]

    data = None
    try:
        data = json.loads(_strip_code_fence(response))
    except Exception:
        # 部分模型会在 JSON 外层包一段说明文字或 markdown fence。
        # API 调用方只需要稳定结构，所以这里尝试提取第一个 JSON object。
        data = _extract_embedded_json(response, "{")

    if not isinstance(data, dict):
        raise ValueError("social metadata response is not a JSON object")

    title = _clamp_text(data.get("title", ""), spec["title_max"])
    caption = _clamp_text(data.get("caption", ""), spec["caption_max"])
    hashtags = _normalize_hashtags(data.get("hashtags", []), spec["hashtag_count"])

    if not title and not caption:
        raise ValueError("social metadata response is missing both title and caption")

    return {"title": title, "caption": caption, "hashtags": hashtags}


# A period with a following space is not the end of the first sentence when
# it marks a numbered tip at the start of a line ("1. Save weekly."), closes a
# dotted abbreviation ("U.S. policy", "10:30 a.m."), or follows a short title
# ("No. 1", "Mr. Smith", "Fig. 3"). "My score is 42." and "option A." still end
# the sentence. "2.0" has no space after the dot and never reaches this check.
_SOCIAL_TITLE_ABBREVIATIONS = frozenset(
    {
        *("no", "fig", "vol", "mr", "mrs", "ms", "dr", "st", "prof", "jr", "sr", "mt", "vs"),
        *("gen", "lt", "col", "capt", "sgt", "sen", "gov"),
        # Portuguese and Spanish titles: "a Dra. Ana", "la Srta. López", "Sto. Antônio".
        *("srs", "sres", "sra", "sras", "srta", "srtas", "dra", "dras"),
        *("profa", "profas", "sta", "sto", "dña"),
    }
)
_SOCIAL_TITLE_BREAK = re.compile(r"(?<=[.!?])\s+|(?<=[。！？])\s*")
_SOCIAL_TITLE_TOKEN = re.compile(r"[A-Za-zÀ-ÖØ-öø-ÿ]+$|[0-9]+$")


def _first_social_title_sentence(script: str) -> str:
    """Return the first sentence of a fallback title."""
    for match in _SOCIAL_TITLE_BREAK.finditer(script):
        punctuation = script[match.start() - 1]
        if punctuation != ".":
            return script[: match.start()]
        head = script[: match.start() - 1]
        token = _SOCIAL_TITLE_TOKEN.search(head)
        if token is None:
            return script[: match.start()]
        word = token.group()
        before = head[: token.start()].rstrip(" \t")
        if word.isdigit():
            is_marker = not before or before.endswith("\n")
        elif len(word) == 1:
            is_marker = before.endswith(".")
        else:
            is_marker = word.lower() in _SOCIAL_TITLE_ABBREVIATIONS
        if not is_marker:
            return script[: match.start()]
    return script


def _fallback_social_metadata(
    video_subject: str, video_script: str, platform: str
) -> dict:
    spec = SOCIAL_PLATFORMS[_resolve_social_platform(platform)]
    subject = (video_subject or "").strip()
    script = (video_script or "").strip()

    title = subject
    if not title and script:
        # 中日文句末通常没有空格；英文仍要求空白，避免拆开 2.0 等数字。
        title = _first_social_title_sentence(script)

    return {
        "title": _clamp_text(title, spec["title_max"]),
        "caption": _clamp_text(script or subject, spec["caption_max"]),
        "hashtags": _normalize_hashtags(DEFAULT_SOCIAL_HASHTAGS, spec["hashtag_count"]),
    }


def generate_social_metadata(
    video_subject: str,
    video_script: str = "",
    language: str = DEFAULT_SOCIAL_LANGUAGE,
    platform: str = DEFAULT_SOCIAL_PLATFORM,
) -> dict:
    """
    生成短视频发布文案元数据。

    返回结构固定为 `{"title": str, "caption": str, "hashtags": List[str]}`。
    如果 LLM 不可用或返回格式异常，会降级为通用启发式结果，保证 API
    调用方始终拿到可展示、可发布前编辑的数据结构。
    """
    platform = _resolve_social_platform(platform)
    language = _normalize_social_language(language)
    # Pause tags are for the narration. Without an LLM the script is the caption.
    video_script = utils.remove_pause_tags(video_script or "")
    video_subject = _limit_social_text(
        video_subject, MAX_SOCIAL_SUBJECT_LENGTH, "video_subject"
    )
    video_script = _limit_social_text(
        video_script, MAX_SOCIAL_SCRIPT_LENGTH, "video_script"
    )
    prompt = build_social_metadata_prompt(
        video_subject=video_subject,
        video_script=video_script,
        language=language,
        platform=platform,
    )
    logger.info(f"generating social metadata: platform={platform}, language={language}")

    response = ""
    for i in range(_max_retries):
        try:
            with _json_answer():
                response = _generate_response(prompt)
            if isinstance(response, str) and response.startswith("Error: "):
                logger.error(f"failed to generate social metadata: {response}")
                break
            metadata = _parse_social_metadata(response, platform)
            logger.success(f"completed: \n{metadata}")
            return metadata
        except Exception as e:
            logger.warning(f"failed to parse social metadata: {str(e)}")

        if i < _max_retries - 1:
            logger.warning(
                f"failed to generate social metadata, trying again... {i + 1}"
            )

    logger.warning("falling back to heuristic social metadata")
    return _fallback_social_metadata(video_subject, video_script, platform)


if __name__ == "__main__":
    video_subject = "生命的意义是什么"
    script = generate_script(
        video_subject=video_subject, language="zh-CN", paragraph_number=1
    )
    print("######################")
    print(script)
    search_terms = generate_terms(
        video_subject=video_subject, video_script=script, amount=5
    )
    print("######################")
    print(search_terms)
