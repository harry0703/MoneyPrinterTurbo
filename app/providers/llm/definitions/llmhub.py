from app.providers.llm.spec import LLMProviderSpec


PROVIDER = LLMProviderSpec(
    "llmhub",
    "LLM Hub",
    api_key_url="https://www.llmhub.com.cn/keys",
    default_model="qwen4-max",
    default_base_url="https://api.llmhub.com.cn/v1",
    model_docs_url="https://www.llmhub.com.cn/pricing",
)
