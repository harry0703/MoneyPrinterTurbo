from app.providers.llm.spec import LLMProviderSpec


PROVIDER = LLMProviderSpec(
    "ruapi",
    "RuAPI",
    api_key_url="https://www.ruapi.ai/console/token?lng=en",
    default_model="deepseek-flash",
    default_base_url="https://www.ruapi.ai/v1",
    model_docs_url="https://www.ruapi.ai/pricing?lng=en",
)
