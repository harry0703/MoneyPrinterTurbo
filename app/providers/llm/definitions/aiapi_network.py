from app.providers.llm.spec import LLMProviderSpec


PROVIDER = LLMProviderSpec(
    "aiapi_network",
    "AI API (aiapi.network)",
    api_key_url="https://aiapi.network/keys",
    default_model="deepseek-v4.1-flash-1214",
    default_base_url="https://api.aiapi.network/v1",
    model_docs_url="https://aiapi.network/models",
)
