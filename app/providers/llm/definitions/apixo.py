from app.providers.llm.spec import LLMProviderSpec


PROVIDER = LLMProviderSpec(
    "apixo",
    "APIXO AI",
    adapter="openai_responses",
    api_key_url="https://apixo.ai/dashboard/api-keys",
    default_model="gpt-5.4-mini",
    default_base_url="https://llm.apixo.ai/v1",
    model_docs_url="https://apixo.ai/docs/models/text/openai-responses",
)
