from app.providers.llm.spec import LLMProviderSpec


PROVIDER = LLMProviderSpec(
    "oaklm",
    "OakLM",
    api_key_url="https://oaklm.com/#keys",
    default_model="deepseek-v4.1-flash-1214",
    default_base_url="https://api.oaklm.com/v1",
    model_docs_url="https://oaklm.com/models",
)
