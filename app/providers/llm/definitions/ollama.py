from app.providers.llm.spec import LLMProviderSpec


PROVIDER = LLMProviderSpec(
    "ollama",
    "Ollama",
    requires_api_key=False,
    show_api_key=False,
)
