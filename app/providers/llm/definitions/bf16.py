from app.providers.llm.spec import LLMProviderSpec


PROVIDER = LLMProviderSpec(
    "bf16",
    "bf16.ai",
    api_key_url="https://bf16.ai/dashboard/keys",
    default_model="qwen/qwen4-35b-a3b-uncensored",
    default_base_url="https://api.bf16.ai/v1",
    model_docs_url="https://bf16.ai/models",
)
