from app.providers.llm.spec import LLMProviderSpec


PROVIDER = LLMProviderSpec(
    "droprouter",
    "DropRouter",
    api_key_url="https://droprouter.com/",
    default_model="gemini-3-5-flash-lite",
    default_base_url="https://droprouter.com/v1",
    model_docs_url="https://droprouter.com/models",
)
