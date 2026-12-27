from app.providers.llm.spec import LLMProviderSpec


PROVIDER = LLMProviderSpec(
    "kunavo",
    "Kunavo",
    api_key_url="https://kunavo.com/app/keys",
    default_model="claude-haiku-4-5",
    default_base_url="https://api.kunavo.com/v1",
    model_docs_url="https://kunavo.com/models",
)
