from app.providers.llm.spec import LLMProviderSpec


PROVIDER = LLMProviderSpec(
    "impact_relay",
    "Impact Relay",
    api_key_url="https://impact-relay.com/api-keys",
    default_model="deepseek-v4.1-flash-free",
    default_base_url="https://api.impact-relay.com/v1",
    model_docs_url="https://impact-relay.com/models",
)
