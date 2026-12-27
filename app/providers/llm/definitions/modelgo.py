from app.providers.llm.spec import LLMProviderSpec


_MODELGO_TRACKING_QUERY = (
    "utm_source=moneyprinterturbo&utm_medium=sponsorship&utm_content=readme&"
    "campaign_id=moneyprinterturbo&ad_group_id=readme"
)

PROVIDER = LLMProviderSpec(
    "modelgo",
    "ModelGo",
    api_key_url=f"https://modelgo.ai/?{_MODELGO_TRACKING_QUERY}",
    default_model="deepseek-flash",
    default_base_url="https://api.modelgo.ai/v1",
    model_docs_url=f"https://modelgo.ai/models?{_MODELGO_TRACKING_QUERY}",
)
