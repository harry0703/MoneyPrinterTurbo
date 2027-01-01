from app.providers.llm.spec import LLMProviderSpec


PROVIDER = LLMProviderSpec(
    "supertoken",
    "SUPERTOKEN",
    api_key_url="https://supertoken.id/",
    default_model="supertoken/glm-5.3-flash",
    default_base_url="https://api.supertoken.id/v1",
)
