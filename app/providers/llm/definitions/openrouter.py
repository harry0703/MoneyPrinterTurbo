from app.providers.llm.spec import LLMProviderSpec


PROVIDER = LLMProviderSpec(
    "openrouter",
    "OpenRouter",
    api_key_url="https://openrouter.ai/settings/keys",
    default_model="minimax/minimax-m3:free",
    default_base_url="https://openrouter.ai/api/v1",
)
