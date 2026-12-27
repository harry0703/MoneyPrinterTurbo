from app.providers.llm.spec import LLMProviderSpec


PROVIDER = LLMProviderSpec(
    "cloudgpu",
    "CloudGPU",
    api_key_url="https://cloudgpu.app",
    default_model="deepseek-v4-flash",
    default_base_url="https://cloudgpu.app/v1",
    model_docs_url="https://cloudgpu.app/v1/models",
)
