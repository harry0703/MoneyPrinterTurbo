from app.providers.llm.spec import LLMProviderSpec


PROVIDER = LLMProviderSpec(
    "quicksilverpro",
    "QuickSilver Pro",
    api_key_url="https://quicksilverpro.io/dashboard/",
    default_model="deepseek-v4.1-flash-1214",
    default_base_url="https://api.quicksilverpro.io/v1",
    model_docs_url="https://quicksilverpro.io/models/",
)
