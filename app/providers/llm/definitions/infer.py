from app.providers.llm.spec import LLMProviderSpec


PROVIDER = LLMProviderSpec(
    "infer",
    "Infer",
    api_key_url="https://infer.flow7.org/app#/keys",
    default_model="infer/gpt-6.2-sol:low-cost",
    default_base_url="https://infer.flow7.org/v1",
    model_docs_url="https://infer.flow7.org/models",
)
