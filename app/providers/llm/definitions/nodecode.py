from app.providers.llm.spec import LLMProviderSpec


PROVIDER = LLMProviderSpec(
    "nodecode",
    "Nodecode",
    api_key_url="https://nodecode.ai/account/keys",
    default_model="nodecode-cyber-v1",
    default_base_url="https://api.nodecode.ai/v1",
    model_docs_url="https://nodecode.ai/cyber",
)
