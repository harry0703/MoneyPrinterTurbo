from app.providers.llm.spec import LLMProviderSpec


PROVIDER = LLMProviderSpec(
    "flatkey",
    "Flatkey",
    api_key_url="https://console.flatkey.ai/sign-up?redirect=/keys&utm_source=moneyprinterturbo",
    default_model="deepseek-v4-1-flash-1214",
    default_base_url="https://router.flatkey.ai/v1",
    model_docs_url="https://flatkey.ai/models?utm_source=moneyprinterturbo",
)
