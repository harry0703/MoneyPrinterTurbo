from app.providers.llm.spec import LLMProviderSpec


PROVIDER = LLMProviderSpec(
    "hiapi",
    "HiAPI",
    api_key_url="https://hiapi.ai/en/docs?utm_source=webui&utm_medium=sponsor&utm_campaign=moneyprinterturbo&utm_content=llm_quickstart",
    default_model="deepseek-v4-flash",
    default_base_url="https://api.hiapi.sh/v1",
    model_docs_url="https://hiapi.ai/en/models?type=text&utm_source=webui&utm_medium=sponsor&utm_campaign=moneyprinterturbo&utm_content=llm_models",
)
