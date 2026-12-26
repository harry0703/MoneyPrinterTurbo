from app.providers.llm.spec import LLMProviderSpec


PROVIDER = LLMProviderSpec(
    "ainestra",
    "Ainestra Cloud",
    api_key_url="https://ainestracloud.com/",
    default_model="deepseek-v4-pro",
    default_base_url="https://api.ainestracloud.com/v1",
    model_docs_url="https://ainestracloud.com/models/",
)
