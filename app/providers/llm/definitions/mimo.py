from app.providers.llm.spec import LLMProviderSpec


PROVIDER = LLMProviderSpec(
    "mimo",
    "Xiaomi MiMo",
    api_key_url=(
        "https://platform.xiaomimimo.com/docs/zh-CN/quick-start/first-api-call"
    ),
    default_model="mimo-v2.5-pro",
    default_base_url="https://api.xiaomimimo.com/v1",
)
