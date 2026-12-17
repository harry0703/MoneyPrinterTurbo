from app.providers.llm.spec import LLMProviderSpec


PROVIDER = LLMProviderSpec(
    "88api",
    "88API",
    api_key_url="https://88api.net/sign-up?aff=M69i",
    default_model="deepseek-v4-flash",
    default_base_url="https://api.88api.net/v1",
)
