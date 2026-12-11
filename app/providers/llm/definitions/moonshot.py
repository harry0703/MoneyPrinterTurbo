from app.providers.llm.spec import (
    LLMProviderEndpoint,
    LLMProviderSpec,
)


PROVIDER = LLMProviderSpec(
    "moonshot",
    "Kimi API",
    default_model="kimi-k3",
    service_endpoints=(
        LLMProviderEndpoint(
            endpoint_id="china",
            default_label="China",
            base_url="https://api.moonshot.cn/v1",
            api_key_url=(
                "https://platform.kimi.com?"
                "track_id=track-6eec1e56a4494e52adcaebbcbbefce59&"
                "aff=moneyprinterturbo"
            ),
            model_docs_url=(
                "https://platform.kimi.com/docs/models?"
                "track_id=track-6eec1e56a4494e52adcaebbcbbefce59&"
                "aff=moneyprinterturbo"
            ),
        ),
        LLMProviderEndpoint(
            endpoint_id="global",
            default_label="Global",
            base_url="https://api.moonshot.ai/v1",
            api_key_url=(
                "https://platform.kimi.ai?"
                "track_id=track-9e3b711aa2594e378f6fe5b8de718a76&"
                "aff=moneyprinterturbo"
            ),
            model_docs_url=(
                "https://platform.kimi.ai/docs/models?"
                "track_id=track-9e3b711aa2594e378f6fe5b8de718a76&"
                "aff=moneyprinterturbo"
            ),
        ),
    ),
    default_service_endpoint_id="china",
    international_service_endpoint_id="global",
)
