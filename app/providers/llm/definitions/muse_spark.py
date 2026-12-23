from app.providers.llm.spec import LLMProviderSpec


PROVIDER = LLMProviderSpec(
    "muse_spark",
    "Muse Spark",
    api_key_url="https://dev.meta.ai/docs/authentication",
    default_model="muse-spark-1.3",
    default_base_url="https://api.meta.ai/v1",
    model_docs_url="https://dev.meta.ai/docs/models",
)
