from app.providers.llm.spec import LLMProviderSpec


PROVIDER = LLMProviderSpec(
    "openrouter",
    "OpenRouter",
    api_key_url="https://openrouter.ai/settings/keys",
    # openrouter/free routes to a currently available free model, so the
    # default keeps working when individual free models are retired.
    default_model="openrouter/free",
    default_base_url="https://openrouter.ai/api/v1",
    # Former defaults/recommendations that OpenRouter no longer serves.
    deprecated_models=("minimax/minimax-m3:free", "z-ai/glm-5.2:free"),
    # Optional app attribution: https://openrouter.ai/docs/app-attribution
    request_headers=(
        ("HTTP-Referer", "https://github.com/harry0703/MoneyPrinterTurbo"),
        ("X-OpenRouter-Title", "MoneyPrinterTurbo"),
    ),
)
