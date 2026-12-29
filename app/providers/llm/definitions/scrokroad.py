from app.providers.llm.spec import LLMProviderSpec


PROVIDER = LLMProviderSpec(
    "scrokroad",
    "Scrokroad",
    api_key_url="https://scrokroad.com/dashboard/keys",
    default_model="deepseek-v4.1-flash",
    default_base_url="https://api.scrokroad.com/v1",
    model_docs_url="https://scrokroad.com/models",
)
