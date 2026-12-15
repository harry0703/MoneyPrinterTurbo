from app.providers.llm.spec import LLMProviderSpec


PROVIDER = LLMProviderSpec(
    "pollinations",
    "Pollinations AI",
    api_key_url="https://enter.pollinations.ai/",
    default_model="openai-fast",
    default_base_url="https://gen.pollinations.ai/v1",
    deprecated_models=("default",),
    deprecated_base_urls=("https://text.pollinations.ai/openai",),
)
