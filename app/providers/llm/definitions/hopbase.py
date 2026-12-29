from app.providers.llm.spec import LLMProviderSpec


PROVIDER = LLMProviderSpec(
    "hopbase",
    "HopBase",
    api_key_url="https://hop-base.com",
    default_model="gpt-5.4-mini",
    default_base_url="https://api.hop-base.com/v1",
    model_docs_url="https://api.hop-base.com/api/v1/models/pricing",
)
