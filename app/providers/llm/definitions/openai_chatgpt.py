from app.providers.llm.spec import (
    LLMProviderField,
    LLMProviderSpec,
)


PROVIDER = LLMProviderSpec(
    "openai_chatgpt",
    "ChatGPT (OAuth)",
    adapter="openai_chatgpt",
    requires_api_key=False,
    show_api_key=False,
    requires_base_url=False,
    show_base_url=False,
    extra_fields=(
        LLMProviderField("timeout", "Timeout (seconds)", default_value="300"),
    ),
)
