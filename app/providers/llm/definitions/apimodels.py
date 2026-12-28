from app.providers.llm.spec import LLMProviderSpec


PROVIDER = LLMProviderSpec(
    "apimodels",
    "apimodels.app",
    api_key_url="https://apimodels.app/console/api-keys",
    default_model="deepseek-v4-flash",
    default_base_url="https://api.apimodels.app/v1",
    model_docs_url="https://apimodels.app/docs/llm",
)
