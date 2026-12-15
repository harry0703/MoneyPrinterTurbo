from app.providers.llm.spec import LLMProviderSpec


PROVIDER = LLMProviderSpec(
    "evolink",
    "EvoLink",
    api_key_url="https://evolink.ai/dashboard/keys",
    default_model="gpt-5.5",
    default_base_url="https://direct.evolink.ai/v1",
)
