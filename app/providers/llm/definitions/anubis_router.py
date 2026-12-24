from app.providers.llm.spec import LLMProviderSpec


PROVIDER = LLMProviderSpec(
    "anubis_router",
    "Anubis Router",
    api_key_url="https://anubisrouter.com/console/keys",
    default_base_url="https://api.anubisrouter.com/v1",
    requires_model_name=True,
)
