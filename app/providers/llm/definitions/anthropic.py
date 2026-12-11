from app.providers.llm.spec import LLMProviderSpec


PROVIDER = LLMProviderSpec(
    "anthropic",
    "Anthropic Claude",
    api_key_url="https://platform.claude.com/settings/keys",
    default_model="claude-sonnet-5",
    default_base_url="https://api.anthropic.com/v1/",
)
