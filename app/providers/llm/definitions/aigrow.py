from app.providers.llm.spec import LLMProviderSpec


PROVIDER = LLMProviderSpec(
    "aigrow",
    "AIGROW",
    api_key_url="https://aigrow.gg/dashboard/api",
    default_model="claude-haiku-5.5",
    default_base_url="https://aigrow.gg/v1",
    model_docs_url="https://aigrow.gg/v1/models",
)
