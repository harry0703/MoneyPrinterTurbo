from app.providers.llm.spec import LLMProviderSpec


PROVIDER = LLMProviderSpec(
    "deepseek",
    "DeepSeek",
    api_key_url="https://platform.deepseek.com/api_keys",
    default_model="deepseek-v4-pro",
    default_base_url="https://api.deepseek.com",
)
