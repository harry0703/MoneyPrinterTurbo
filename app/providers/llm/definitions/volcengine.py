from app.providers.llm.spec import LLMProviderSpec


PROVIDER = LLMProviderSpec(
    "volcengine",
    "Volcengine Ark",
    api_key_url=(
        "https://www.volcengine.com/activity/ai618?utm_campaign=hw&"
        "utm_content=hw&utm_medium=devrel_tool_web&utm_source=OWO&"
        "utm_term=MoneyPrinterTurbo"
    ),
    default_model="doubao-seed-2-1-turbo-260628",
    default_base_url="https://ark.cn-beijing.volces.com/api/v3",
)
