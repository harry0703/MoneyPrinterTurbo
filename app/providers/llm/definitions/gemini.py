from app.providers.llm.spec import LLMProviderSpec


PROVIDER = LLMProviderSpec(
    "gemini",
    "Google Gemini",
    adapter="gemini",
    api_key_url="https://aistudio.google.com/app/apikey",
    default_model="gemini-3.1-pro-preview",
    requires_base_url=False,
    show_base_url=False,
    deprecated_models=("gemini-pro", "gemini-1.0-pro"),
)
