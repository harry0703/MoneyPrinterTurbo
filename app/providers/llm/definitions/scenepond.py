from app.providers.llm.spec import LLMProviderSpec


PROVIDER = LLMProviderSpec(
    "scenepond",
    "Scenepond",
    api_key_url="https://open.scenepond.ai/keys",
    default_model="deepseek-flash",
    default_base_url="https://open.scenepond.ai/v1",
    model_docs_url="https://open.scenepond.ai/models",
)
