from app.providers.llm.spec import LLMProviderSpec


PROVIDER = LLMProviderSpec(
    "cheapaimodel",
    "cheapaimodel",
    api_key_url="https://console.cheapaimodel.ai/keys",
    default_model="deepseek-v4-1-flash",
    default_base_url="https://api.cheapaimodel.ai/v1",
    model_docs_url="https://cheapaimodel.ai/models",
)
