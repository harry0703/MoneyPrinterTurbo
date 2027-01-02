from app.providers.llm.spec import LLMProviderSpec


PROVIDER = LLMProviderSpec(
    "hips",
    "HIPS",
    api_key_url="https://console.hips.com/keys",
    default_model="deepseek-v4.1-flash",
    default_base_url="https://ai.hips.com/v1",
    model_docs_url="https://hips.com/inference/models",
)
