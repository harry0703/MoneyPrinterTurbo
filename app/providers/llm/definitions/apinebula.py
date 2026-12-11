from app.providers.llm.spec import LLMProviderSpec


PROVIDER = LLMProviderSpec(
    "apinebula",
    "APINEBULA",
    api_key_url="https://apinebula.ai/ref/luDuqJIb",
    default_model="gpt-6.1-sol",
    default_base_url="https://apinebula.ai/v1",
    model_docs_url="https://apinebula.ai/zh/pricing",
)
