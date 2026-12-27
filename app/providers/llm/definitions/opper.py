from app.providers.llm.spec import LLMProviderSpec


PROVIDER = LLMProviderSpec(
    "opper",
    "Opper",
    api_key_url="https://platform.opper.ai",
    default_model="gpt-5.4-mini",
    default_base_url="https://api.opper.ai/v3/compat",
    model_docs_url="https://opper.ai/models",
)
