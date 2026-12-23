from app.providers.llm.spec import LLMProviderSpec


PROVIDER = LLMProviderSpec(
    "sidehop",
    "Sidehop",
    api_key_url="https://sidehop.com/dashboard/keys/",
    default_model="glm-5.3",
    default_base_url="https://api.sidehop.com/v1",
    model_docs_url="https://sidehop.com/models/",
)
