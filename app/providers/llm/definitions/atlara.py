from app.providers.llm.spec import LLMProviderSpec


PROVIDER = LLMProviderSpec(
    "atlara",
    "Atlara",
    api_key_url="https://cloud.atlara.ai",
    default_model="DeepSeek-V4.1-Flash",
    default_base_url="https://api.atlara.ai/v1",
    model_docs_url="https://cloud.atlara.ai/docs",
)
