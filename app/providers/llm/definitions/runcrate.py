from app.providers.llm.spec import LLMProviderSpec


PROVIDER = LLMProviderSpec(
    "runcrate",
    "Runcrate",
    api_key_url="https://www.runcrate.ai/dashboard/api-keys?utm_source=MoneyPrinterTurbo&utm_medium=directory&utm_campaign=gpu_pricing",
    default_model="deepseek-ai/DeepSeek-V4.1-Flash",
    default_base_url="https://api.runcrate.ai/v1",
    model_docs_url="https://www.runcrate.ai/inference/pricing?utm_source=MoneyPrinterTurbo&utm_medium=directory&utm_campaign=gpu_pricing",
)
