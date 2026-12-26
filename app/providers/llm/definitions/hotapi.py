from app.providers.llm.spec import LLMProviderSpec


PROVIDER = LLMProviderSpec(
    "hotapi",
    "HotAPI",
    api_key_url="https://hotapi.ai/en/docs/getting-started",
    default_model="qwen3.8-27b-spicy",
    default_base_url="https://api.hotapi.ai/v1",
    model_docs_url="https://hotapi.ai/en/docs/guides/chat-completions",
)
