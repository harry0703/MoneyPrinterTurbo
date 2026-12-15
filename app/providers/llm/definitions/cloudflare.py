from app.providers.llm.spec import (
    LLMProviderField,
    LLMProviderSpec,
)


PROVIDER = LLMProviderSpec(
    "cloudflare",
    "Cloudflare AI Gateway",
    adapter="cloudflare_ai_gateway",
    api_key_url="https://dash.cloudflare.com/",
    default_model="openai/gpt-4.1-mini",
    requires_base_url=False,
    show_base_url=False,
    deprecated_models=("@cf/meta/llama-3.1-8b-instruct",),
    extra_fields=(
        LLMProviderField("account_id", "Account ID", required=True),
        LLMProviderField(
            "gateway_id",
            "Gateway ID",
            default_value="default",
        ),
    ),
)
