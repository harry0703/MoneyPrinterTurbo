from app.providers.llm.spec import LLMProviderSpec


PROVIDER = LLMProviderSpec(
    "dory2_metal",
    "dory2-metal",
    api_key_url="https://github.com/maralski/dory2-metal",
    default_model="dory2-4b",
    default_base_url="http://127.0.0.1:8427/v1",
    requires_api_key=False,
)
