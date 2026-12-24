from app.providers.llm.spec import LLMProviderSpec


PROVIDER = LLMProviderSpec(
    "haryai",
    "HaryAI",
    api_key_url="https://haryai.com/signup?utm_source=moneyprinterturbo",
    default_model="deepseek-flash",
    default_base_url="https://api.haryai.com/v1",
    model_docs_url="https://haryai.com/pricing?utm_source=moneyprinterturbo",
)
