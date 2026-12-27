from app.providers.llm.spec import LLMProviderSpec


PROVIDER = LLMProviderSpec(
    "gutsverse",
    "Guts Verse",
    api_key_url="https://gutsverse.com/console",
    default_model="deepseek-v4.1-flash",
    default_base_url="https://api.gutsverse.com/v1",
    model_docs_url="https://gutsverse.com/models",
)
