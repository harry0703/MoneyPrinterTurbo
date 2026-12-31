from app.providers.llm.spec import LLMProviderSpec


PROVIDER = LLMProviderSpec(
    "builditomi",
    "BuildItOmi",
    api_key_url="https://arka.builditomi.com/keys",
    default_model="arka-1.3-max",
    default_base_url="https://api.builditomi.com/v1",
    model_docs_url="https://arka.builditomi.com/docs",
)
