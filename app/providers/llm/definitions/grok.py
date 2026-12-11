from app.providers.llm.spec import LLMProviderSpec


PROVIDER = LLMProviderSpec(
    "grok",
    "xAI Grok",
    api_key_url="https://console.x.ai/",
    default_model="grok-4.3",
    default_base_url="https://api.x.ai/v1",
)
