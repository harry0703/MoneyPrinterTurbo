from app.providers.llm.spec import LLMProviderSpec


PROVIDER = LLMProviderSpec(
    "88api",
    "88API",
    api_key_url="https://88api.net?utm_source=webui&utm_medium=sponsorship&utm_campaign=moneyprinterturbo&utm_content=llm_setup",
    default_model="deepseek-v4-flash",
    default_base_url="https://api.88api.net/v1",
)
