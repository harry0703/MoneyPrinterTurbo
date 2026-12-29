from app.providers.llm.spec import LLMProviderSpec


PROVIDER = LLMProviderSpec(
    "voight",
    "Voight",
    api_key_url="https://dashboard.voight.xyz/keys",
    default_model="z-ai/glm-5.3-flash",
    default_base_url="https://gateway.voight.xyz/v1",
    model_docs_url="https://voight.xyz/models",
)
