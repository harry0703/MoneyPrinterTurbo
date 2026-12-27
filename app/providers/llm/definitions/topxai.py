from app.providers.llm.spec import LLMProviderSpec


PROVIDER = LLMProviderSpec(
    "topxai",
    "TopxAI",
    api_key_url="https://api.topxai.xyz/keys",
    default_model="topx-pip",
    default_base_url="https://api.topxai.xyz/v1",
    model_docs_url="https://api.topxai.xyz/pricing",
)
