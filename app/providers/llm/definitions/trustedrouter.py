from app.providers.llm.spec import LLMProviderSpec


PROVIDER = LLMProviderSpec(
    "trustedrouter",
    "TrustedRouter",
    api_key_url="https://trustedrouter.com/console/api-keys",
    default_model="deepseek/deepseek-v4-flash",
    default_base_url="https://api.trustedrouter.com/v1",
    model_docs_url="https://trustedrouter.com/models",
)
