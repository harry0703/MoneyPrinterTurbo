from app.providers.llm.spec import LLMProviderSpec


PROVIDER = LLMProviderSpec(
    "rapid_mlx",
    "Rapid-MLX",
    api_key_url="https://github.com/raullenchai/Rapid-MLX",
    default_base_url="http://127.0.0.1:8000/v1",
    requires_api_key=False,
)
