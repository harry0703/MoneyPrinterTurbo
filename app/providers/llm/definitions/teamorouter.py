from app.providers.llm.spec import LLMProviderSpec


PROVIDER = LLMProviderSpec(
    "teamorouter",
    "TeamoRouter",
    api_key_url="https://teamorouter.com/dashboard",
    default_model="deepseek-v4-flash",
    default_base_url="https://api.teamorouter.com/v1",
    model_docs_url="https://teamorouter.com/models",
)
