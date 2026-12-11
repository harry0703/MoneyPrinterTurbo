from app.providers.llm.spec import LLMProviderSpec


PROVIDER = LLMProviderSpec(
    "brocoding",
    "Brocoding",
    api_key_url="https://brocod.ing/keys",
    default_model="deepseek-v4.1-flash",
    default_base_url="https://brocod.ing/v1",
    model_docs_url="https://brocod.ing/models",
)
