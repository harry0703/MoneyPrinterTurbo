from app.providers.llm.spec import LLMProviderSpec


PROVIDER = LLMProviderSpec(
    "futureinfra",
    "FutureInfra",
    api_key_url="https://futureinfra.ai/console/?screen=ai-router",
    default_model="openai/gpt-6-luna",
    default_base_url="https://futureinfra.ai/v1/ai",
    model_docs_url="https://futureinfra.ai/ai/",
)
