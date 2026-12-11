from app.providers.llm.spec import LLMProviderSpec


_MODELFLARE_TRACKING_QUERY = "utm_source=github&utm_campaign=moneyprinterturbo"

PROVIDER = LLMProviderSpec(
    "modelflare",
    "Modelflare",
    api_key_url=f"https://modelflare.dev/sign-up?{_MODELFLARE_TRACKING_QUERY}",
    default_model="gpt-5.6-sol",
    default_base_url="https://modelflare.dev/v1",
    model_docs_url=f"https://modelflare.dev/pricing?{_MODELFLARE_TRACKING_QUERY}",
)
