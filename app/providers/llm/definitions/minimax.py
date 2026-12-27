from app.providers.llm.spec import LLMProviderSpec


PROVIDER = LLMProviderSpec(
    "minimax",
    "MiniMax",
    api_key_url="https://platform.minimax.io/",
    default_model="MiniMax-M3",
    default_base_url="https://api.minimax.io/v1",
)
