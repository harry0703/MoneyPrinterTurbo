from app.providers.llm.spec import LLMProviderSpec


PROVIDER = LLMProviderSpec(
    "saetta_ai",
    "Saetta AI",
    api_key_url="https://saettaai.com/account?tab=keys",
    default_model="saetta-ai",
    default_base_url="https://saettaai.com/api/v1",
    model_docs_url="https://saettaai.com/ai-docs.html",
    # 本周用量用完后，重试不会成功，直接返回服务商的提示。
    non_retryable_errors=((403, "week_used_up"),),
)
