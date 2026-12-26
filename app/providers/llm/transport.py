"""Small shared helpers for LLM transport limits, cleanup and error redaction."""

from contextlib import contextmanager
from contextvars import ContextVar
import html
import math
import re

from loguru import logger


DEFAULT_SUBSCRIPTION_TIMEOUT_SECONDS = 300.0
REDIRECT_BASE_URL_HINT = (
    "automatic HTTP redirects are disabled to protect API credentials; "
    "set Base URL directly to the final API endpoint"
)
_active_error_credentials: ContextVar[object] = ContextVar(
    "llm_active_error_credentials", default=()
)

_URL_USERINFO_RE = re.compile(
    r"((?:https?|wss?)://)([^/\s?#@]+@)", re.IGNORECASE
)
_SENSITIVE_QUERY_RE = re.compile(
    r"([?&](?:api[_-]?key|access[_-]?token|token|key|secret|password)=)([^&#\s]+)",
    re.IGNORECASE,
)
_HTML_DOCUMENT_RE = re.compile(r"<!doctype\s+html\b|<html[\s>]", re.IGNORECASE)
_HTML_TITLE_RE = re.compile(
    r"<title\b[^>]*>(.*?)</title\s*>", re.IGNORECASE | re.DOTALL
)
_HTML_TAG_RE = re.compile(r"<[^>]+>")


def coerce_subscription_timeout(value, config_key: str):
    """
    把配置里的超时值解析成正的有限秒数。

    TOML 既可能写成 `claude_code_timeout = 300`（int/float），也可能写成
    `"300"`（字符串），因此不能直接调用 `strip()`。nan / inf 会让
    `subprocess.run(timeout=...)` 永久阻塞，这里一并拒绝。
    """
    if value is None:
        return DEFAULT_SUBSCRIPTION_TIMEOUT_SECONDS

    if isinstance(value, bool):
        # bool 是 int 的子类，但 True 秒显然不是用户想要的超时配置。
        raise ValueError(f"{config_key} must be a number of seconds, got {value!r}")

    if isinstance(value, str):
        text = value.strip()
        if not text:
            return DEFAULT_SUBSCRIPTION_TIMEOUT_SECONDS
        try:
            seconds = float(text)
        except ValueError:
            raise ValueError(
                f"{config_key} must be a number of seconds, got {value!r}"
            ) from None
    elif isinstance(value, (int, float)):
        seconds = float(value)
    else:
        raise ValueError(f"{config_key} must be a number of seconds, got {value!r}")

    if not math.isfinite(seconds):
        raise ValueError(f"{config_key} must be a finite number, got {value!r}")
    if seconds <= 0:
        raise ValueError(f"{config_key} must be greater than 0, got {value!r}")
    return seconds


@contextmanager
def bind_error_credentials(credentials):
    """Make request credentials available to inner response/HTML formatters.

    Inner helpers shorten long gateway errors, refusals and HTML titles before
    raising; binding the live credentials collection lets them redact the full
    untruncated text first so a secret spanning the length cutoff never leaks.
    """
    token = _active_error_credentials.set(credentials)
    try:
        yield
    finally:
        _active_error_credentials.reset(token)


def _effective_credentials(credentials=()) -> set[str]:
    values: set[str] = set()
    for source in (_active_error_credentials.get(), credentials):
        if source:
            for value in source:
                if isinstance(value, str) and value.strip():
                    values.add(value.strip())
    return values


def redact_sensitive_text(text: str, *, credentials=()) -> str:
    """Redact URL userinfo, query tokens and configured secrets on full text."""
    message = _URL_USERINFO_RE.sub(r"\1***:***@", text)
    message = _SENSITIVE_QUERY_RE.sub(r"\1***", message)
    # Gateways may also echo a submitted key in an authentication error body.
    # Redact by value rather than assuming every provider uses the same prefix.
    for value in sorted(_effective_credentials(credentials), key=len, reverse=True):
        message = message.replace(value, "***")
    return message


def shorten_error_text(text: str, *, limit: int = 500, credentials=()) -> str:
    """Redact full untruncated text before shortening to `limit` characters."""
    return redact_sensitive_text(text, credentials=credentials)[:limit]


def _extract_http_status_code(error: object) -> int | None:
    for attr in ("status_code", "code"):
        value = getattr(error, attr, None)
        if isinstance(value, int) and not isinstance(value, bool):
            return value
    response = getattr(error, "response", None)
    status_code = getattr(response, "status_code", None)
    if isinstance(status_code, int) and not isinstance(status_code, bool):
        return status_code
    return None


def summarize_html_document(
    text: str, *, credentials=()
) -> tuple[int, str] | None:
    """Locate an embedded HTML page and extract a short plain-text title.

    Gateways behind CDNs/reverse proxies or misconfigured Base URLs (such as a
    dashboard root missing `/v1`) often return multi-kilobyte HTML documents.
    Secrets are redacted on the full unescaped title before applying the
    120-character cap so a key spanning the cutoff cannot leak a prefix.
    """
    match = _HTML_DOCUMENT_RE.search(text)
    if match is None:
        return None
    title = ""
    title_match = _HTML_TITLE_RE.search(text, match.start())
    if title_match is not None:
        raw_title = html.unescape(_HTML_TAG_RE.sub(" ", title_match.group(1)))
        normalized_title = " ".join(raw_title.split())
        title = shorten_error_text(
            normalized_title, limit=120, credentials=credentials
        )
    return match.start(), title


def sanitize_error_message(error: object, *, credentials=()) -> str:
    """
    清理返回给 WebUI/API 的错误信息，避免自定义 base_url 中的凭据泄露。

    一些 OpenAI-compatible SDK 会把请求 URL 原样拼进异常信息。如果用户为了
    代理网关配置了 `https://user:pass@example.com/v1`，直接返回 `str(e)`
    就会把密码暴露给页面、API 调用方或后续日志。这里仅处理错误文案，不改变
    实际请求地址，避免影响正常调用链路。
    """
    message = redact_sensitive_text(str(error), credentials=credentials)
    status_code = _extract_http_status_code(error)
    html_summary = summarize_html_document(message, credentials=credentials)
    if html_summary is not None:
        start, title = html_summary
        prefix = message[:start].strip()
        if not prefix and isinstance(status_code, int):
            prefix = f"HTTP {status_code}"
        summary = f"[HTML error page: {title}]" if title else "[HTML error page]"
        message = f"{prefix} {summary}" if prefix else summary
    if (
        isinstance(status_code, int)
        and 300 <= status_code < 400
        and "final api endpoint" not in message.lower()
    ):
        message = f"{message} ({REDIRECT_BASE_URL_HINT})"
    return message


def disable_client_redirects(client):
    """Disable automatic HTTP redirects on SDK clients carrying credentials.

    OpenAI/AzureOpenAI (`client._client`) and Google GenAI
    (`client._api_client._httpx_client`) construct internal httpx clients with
    `follow_redirects=True` by default, which can forward custom API-key
    headers or replay prompt payloads to untrusted redirect destinations.
    """
    for http_client in (
        getattr(client, "_client", None),
        getattr(getattr(client, "_api_client", None), "_httpx_client", None),
    ):
        if isinstance(getattr(http_client, "follow_redirects", None), bool):
            http_client.follow_redirects = False
    return client


def sdk_transport_options(request_timeout, max_retries) -> dict:
    """把可选的超时/重试约束转换为 OpenAI SDK 客户端构造参数。

    两个参数传 None 时返回空字典，客户端继续使用 SDK 默认值（600 秒超时、
    2 次自动重试），因此脚本生成等常规链路行为保持不变；只有连接测试这类
    需要快速失败的调用方显式传入有界值时，请求预算才会被收紧。
    """
    options = {}
    if request_timeout is not None:
        options["timeout"] = request_timeout
    if max_retries is not None:
        options["max_retries"] = max_retries
    return options


def close_transport(*resources) -> None:
    for resource in resources:
        close = getattr(resource, "close", None)
        if callable(close):
            try:
                close()
            except Exception as cleanup_error:
                logger.warning(
                    f"could not close LLM transport: {type(cleanup_error).__name__}"
                )
