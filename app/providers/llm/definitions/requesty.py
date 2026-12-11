from app.providers.llm.spec import LLMProviderSpec


PROVIDER = LLMProviderSpec(
    "requesty",
    "Requesty",
    api_key_url="https://app.requesty.ai/api-keys",
    default_model="openai/gpt-5.4-mini",
    default_base_url="https://router.requesty.ai/v1",
    model_docs_url="https://www.requesty.ai/models",
)
