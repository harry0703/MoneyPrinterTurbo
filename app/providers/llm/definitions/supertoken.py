from app.providers.llm.spec import LLMProviderSpec


PROVIDER = LLMProviderSpec(
    "supertoken",
    "SUPERTOKEN",
    api_key_url="https://supertoken.id/",
    default_model="st/GLM-5.3-Flash",
    default_base_url="https://api.supertoken.id/v1",
)
