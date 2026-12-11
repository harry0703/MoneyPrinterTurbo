from app.providers.llm.spec import LLMProviderSpec


PROVIDER = LLMProviderSpec(
    "aimlapi",
    "AIML API",
    api_key_url="https://aimlapi.com/app/keys",
    default_model="openai/gpt-5-5",
    default_base_url="https://api.aimlapi.com/v1",
)
