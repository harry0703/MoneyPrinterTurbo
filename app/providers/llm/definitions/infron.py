from app.providers.llm.spec import LLMProviderSpec


PROVIDER = LLMProviderSpec(
    "infron",
    "Infron",
    api_key_url="https://infron.ai/dashboard/apiKeys",
    default_model="openai/gpt-4o-mini",
    default_base_url="https://llm.onerouter.pro/v1",
    model_docs_url="https://infron.ai/models",
)
