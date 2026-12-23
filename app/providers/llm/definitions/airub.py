from app.providers.llm.spec import LLMProviderSpec


PROVIDER = LLMProviderSpec(
    "airub",
    "airub",
    api_key_url="https://airub.ru/cabinet/keys",
    default_model="gpt-5.4-mini",
    default_base_url="https://api.airub.ru/v1",
    model_docs_url="https://airub.ru/models",
)
