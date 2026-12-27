from app.providers.llm.spec import LLMProviderSpec


PROVIDER = LLMProviderSpec(
    "fluence",
    "Fluence",
    api_key_url="https://inference.fluence.cloud/app/keys",
    default_model="deepseek/deepseek-v4.1-flash",
    default_base_url="https://api.fluence.cloud/v1",
    model_docs_url="https://inference.fluence.cloud/models",
)
