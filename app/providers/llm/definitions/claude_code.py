from app.providers.llm.spec import (
    LLMProviderField,
    LLMProviderSpec,
)


# Claude 订阅（Pro / Max / Team）不签发 API Key，凭证只能由 Claude Code
# 官方客户端使用，因此这个 Provider 不走 HTTP 接口，而是调用本机已登录
# 的 claude CLI。模型名留空即沿用 CLI 当前的默认模型。
PROVIDER = LLMProviderSpec(
    "claude_code",
    "Claude Code",
    adapter="claude_code",
    requires_api_key=False,
    show_api_key=False,
    requires_base_url=False,
    show_base_url=False,
    requires_model_name=False,
    extra_fields=(
        LLMProviderField("cli_path", "Claude CLI Path"),
        LLMProviderField("timeout", "Timeout (seconds)", default_value="300"),
    ),
)
