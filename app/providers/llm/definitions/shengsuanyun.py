from app.providers.llm.spec import LLMProviderSpec


PROVIDER = LLMProviderSpec(
    "shengsuanyun",
    "Shengsuan Cloud",
    api_key_url="https://www.shengsuanyun.com/?from=CH_XUQ4OTSK",
    default_model="deepseek/deepseek-v4-flash",
    default_base_url="https://router.shengsuanyun.com/api/v1",
)
