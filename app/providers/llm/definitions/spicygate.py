from app.providers.llm.spec import LLMProviderSpec


PROVIDER = LLMProviderSpec(
    "spicygate",
    "SpicyGate",
    api_key_url="https://spicygate.cc/console",
    default_model="deepseek-v4.1-flash",
    default_base_url="https://spicygate.cc/v1",
    model_docs_url="https://spicygate.cc/docs",
)
