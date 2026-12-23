from app.providers.llm.spec import LLMProviderSpec


PROVIDER = LLMProviderSpec(
    "jalapeno",
    "Jalapeno Cloud",
    api_key_url="https://www.jalapeno-cloud.ai/MoneyPrinterTurbo",
    default_model="DeepSeek-V4.1-Flash-1214",
    default_base_url="https://api.jalapeno-cloud.ai/v1",
    model_docs_url="https://www.jalapeno-cloud.ai/models",
)
