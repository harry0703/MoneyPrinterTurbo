from app.providers.llm.spec import LLMProviderSpec


PROVIDER = LLMProviderSpec(
    "worldrouter",
    "WorldRouter",
    api_key_url="https://www.worldrouter.ai/dashboard/api-keys",
    default_model="deepseek-v4-flash",
    default_base_url="https://inference-api.worldrouter.ai/v1",
    model_docs_url="https://www.worldrouter.ai/models",
)
