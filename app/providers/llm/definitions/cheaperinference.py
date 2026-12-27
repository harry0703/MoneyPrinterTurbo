from app.providers.llm.spec import LLMProviderSpec


PROVIDER = LLMProviderSpec(
    "cheaperinference",
    "Cheaper Inference",
    api_key_url="https://cheaperinference.com/signup",
    default_model="gpt-5.4-mini",
    default_base_url="https://api.cheaperinference.com/v1",
    model_docs_url="https://cheaperinference.com/#models",
)
