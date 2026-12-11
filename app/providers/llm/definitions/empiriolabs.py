from app.providers.llm.spec import LLMProviderSpec


PROVIDER = LLMProviderSpec(
    "empiriolabs",
    "EmpirioLabs AI",
    api_key_url="https://platform.empiriolabs.ai/dashboard/api-keys",
    default_model="qwen3-8-flash",
    default_base_url="https://api.empiriolabs.ai/v1",
    model_docs_url="https://docs.empiriolabs.ai/models-pricing",
)
