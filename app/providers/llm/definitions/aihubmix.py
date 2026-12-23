from app.providers.llm.spec import LLMProviderSpec


PROVIDER = LLMProviderSpec(
    "aihubmix",
    "AIHubMix",
    api_key_url="https://aihubmix.com/",
    default_model="gpt-5.4-mini",
    default_base_url="https://aihubmix.com/v1",
)
