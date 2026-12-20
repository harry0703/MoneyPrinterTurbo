from app.providers.llm.spec import LLMProviderSpec


PROVIDER = LLMProviderSpec(
    "hopscotch",
    "Hopscotch",
    api_key_url="https://platform.hopscotchlabs.ai/keys",
    default_model="z-ai/glm-5.3",
    default_base_url="https://api.hopscotchlabs.ai/v1",
    model_docs_url="https://hopscotchlabs.ai/models",
)
