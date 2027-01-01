from app.providers.llm.spec import LLMProviderSpec


PROVIDER = LLMProviderSpec(
    "wafer",
    "Wafer",
    api_key_url="https://app.wafer.ai",
    default_model="DeepSeek-V4.1-Flash",
    default_base_url="https://pass.wafer.ai/v1",
    model_docs_url="https://docs.wafer.ai/serverless#available-models",
)
