from app.providers.llm.spec import LLMProviderSpec


# APIMart 同时提供 `/api/v1` 业务接口和 `/v1` OpenAI 兼容接口。
# 当前 LLM 服务层依赖 OpenAI SDK 直接读取 choices，因此必须使用不带
# code/data 外层包装的 `/v1` 入口，不能照搬异步业务接口的地址。
PROVIDER = LLMProviderSpec(
    "apimart",
    "APIMart",
    api_key_url="https://go.apimart.ai/gh-moneyprinterturbo",
    default_model="gpt-5.6-terra",
    default_base_url="https://api.apimart.ai/v1",
)
