from app.providers.llm.spec import LLMProviderSpec


PROVIDER = LLMProviderSpec(
    "a6api",
    "A6API",
    api_key_url="https://a6api.cc/",
    default_model="deepseek-v4-flash",
    default_base_url="https://a6api666.top/v1",
    model_docs_url="https://a6api.cc/#/docs?topic=routing",
    non_retryable_errors=(
        (401, "invalid_api_key"),
        (403, "token_quota_exhausted"),
        (403, "model_not_allowed"),
        (403, "group_access_denied"),
        (403, "access_denied"),
    ),
)
