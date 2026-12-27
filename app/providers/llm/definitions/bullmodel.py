from app.providers.llm.spec import LLMProviderSpec


PROVIDER = LLMProviderSpec(
    "bullmodel",
    "BullModel",
    api_key_url="https://www.bullmodel.com/console/",
    default_model="deepseek-v4.1-flash",
    default_base_url="https://api.bullmodel.com/v1",
    model_docs_url="https://www.bullmodel.com/models",
)
