from app.providers.llm.spec import LLMProviderSpec


PROVIDER = LLMProviderSpec(
    "api_route",
    "API Route",
    api_key_url="https://www.api-route.com",
    default_model="gpt-5.4-mini",
    default_base_url="https://www.api-route.com/v1",
    model_docs_url="https://www.api-route.com/pricing",
)
