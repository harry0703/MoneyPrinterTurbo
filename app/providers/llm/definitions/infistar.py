from app.providers.llm.spec import LLMProviderSpec


PROVIDER = LLMProviderSpec(
    "infistar",
    "Infistar",
    api_key_url="https://infistar.cc/keys",
    default_model="gpt-6-luna",
    default_base_url="https://infistar.cc/v1",
    model_docs_url="https://infistar.cc/pricing",
)
