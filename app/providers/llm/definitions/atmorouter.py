from app.providers.llm.spec import LLMProviderSpec


PROVIDER = LLMProviderSpec(
    "atmorouter",
    "AtmoRouter",
    api_key_url="https://atmorouter.dev/dashboard/keys",
    default_model="zai/glm-5.3",
    default_base_url="https://atmorouter.dev/v1",
    model_docs_url="https://atmorouter.dev/models",
)
