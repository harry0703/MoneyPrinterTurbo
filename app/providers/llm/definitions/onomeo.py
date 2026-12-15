from app.providers.llm.spec import LLMProviderSpec


PROVIDER = LLMProviderSpec(
    "onomeo",
    "onomeo",
    api_key_url="https://onomeo.com/dashboard",
    default_model="auto",
    default_base_url="https://onomeo.com/v1",
    model_docs_url="https://onomeo.com/models",
)
