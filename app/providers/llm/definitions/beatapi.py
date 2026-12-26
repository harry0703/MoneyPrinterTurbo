from app.providers.llm.spec import LLMProviderSpec


PROVIDER = LLMProviderSpec(
    "beatapi",
    "BeatAPI",
    api_key_url="https://beatapi.io/dashboard/apikeys",
    default_model="deepseek-v4.1-flash",
    default_base_url="https://api.beatapi.io/v1",
    model_docs_url="https://docs.beatapi.io/text-api",
)
