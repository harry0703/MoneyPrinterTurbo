from app.providers.llm.spec import LLMProviderSpec


PROVIDER = LLMProviderSpec(
    "llmtr",
    "LLMTR",
    api_key_url="https://llmtr.com/dashboard/keys",
    default_model="qwen/qwen3.8-27b-free",
    default_base_url="https://llmtr.com/v1",
    model_docs_url="https://llmtr.com/models",
)
