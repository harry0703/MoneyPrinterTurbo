from app.providers.llm.spec import LLMProviderSpec


PROVIDER = LLMProviderSpec(
    "groq",
    "Groq",
    api_key_url="https://console.groq.com/keys",
    default_model="openai/gpt-oss-120b",
    default_base_url="https://api.groq.com/openai/v1",
)
