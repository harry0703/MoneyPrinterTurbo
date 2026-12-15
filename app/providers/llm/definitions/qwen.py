from app.providers.llm.spec import LLMProviderSpec


PROVIDER = LLMProviderSpec(
    "qwen",
    "Alibaba Cloud Qwen",
    adapter="qwen",
    api_key_url="https://dashscope.console.aliyun.com/apiKey",
    default_model="qwen-max",
    requires_base_url=False,
    show_base_url=False,
)
