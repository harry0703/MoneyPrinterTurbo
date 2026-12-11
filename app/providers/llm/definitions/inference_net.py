from app.providers.llm.spec import LLMProviderSpec


PROVIDER = LLMProviderSpec(
    "inference_net",
    "Inference.net",
    api_key_url="https://inference.net/dashboard/api-keys",
    default_model="deepseek-v4.1-flash",
    default_base_url="https://api.inference.net/v1",
    model_docs_url="https://inference.net/models",
)
