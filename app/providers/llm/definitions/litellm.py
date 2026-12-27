from app.providers.llm.spec import LLMProviderSpec


PROVIDER = LLMProviderSpec(
    "litellm",
    "LiteLLM",
    adapter="litellm",
    default_model="openai/gpt-6-luna",
    requires_api_key=False,
    requires_base_url=False,
    show_api_key=False,
    show_base_url=False,
)
