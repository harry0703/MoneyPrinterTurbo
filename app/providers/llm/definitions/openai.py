from app.providers.llm.spec import LLMProviderSpec


PROVIDER = LLMProviderSpec(
    "openai",
    "OpenAI API",
    api_key_url="https://platform.openai.com/api-keys",
    default_model="gpt-5.5",
    default_base_url="https://api.openai.com/v1",
)
