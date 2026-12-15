from app.providers.llm.spec import LLMProviderSpec


PROVIDER = LLMProviderSpec(
    "modelscope",
    "Alibaba ModelScope",
    adapter="modelscope",
    api_key_url=("https://modelscope.cn/docs/model-service/API-Inference/intro"),
    default_model="ZhipuAI/GLM-5.2",
    default_base_url="https://api-inference.modelscope.cn/v1/",
)
