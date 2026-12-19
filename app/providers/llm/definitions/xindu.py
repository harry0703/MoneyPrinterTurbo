from app.providers.llm.spec import LLMProviderSpec


PROVIDER = LLMProviderSpec(
    "xindu",
    "Xindu",
    api_key_url="https://xindu.xyz",
    default_model="gpt-5.4-mini",
    default_base_url="https://xindu.xyz/v1",
    model_docs_url="https://xindu.xyz/docs",
)
