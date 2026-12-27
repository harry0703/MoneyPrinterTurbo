from app.providers.llm.spec import LLMProviderSpec


PROVIDER = LLMProviderSpec(
    "uberllm",
    "MartLLM",
    api_key_url="https://martllm.com/signup",
    default_model="deepseek/deepseek-v4-flash",
    default_base_url="https://api.martllm.com/v1",
    model_docs_url="https://martllm.com/models",
)
