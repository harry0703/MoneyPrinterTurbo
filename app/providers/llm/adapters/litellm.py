"""LiteLLM routing."""

from app.providers.llm.response import _extract_chat_completion_text
from app.providers.llm.transport import sdk_transport_options
from app.utils.request_logging import trace_sdk_call


def generate(*, prompt, model_name, llm_provider, base_url, request_timeout, max_retries) -> str:
    import litellm

    if not model_name:
        raise ValueError(
            f"{llm_provider}: model_name is not set, please set it in the config.toml file."
        )

    response = trace_sdk_call(
        llm_provider, base_url, litellm.completion,
        model=model_name,
        messages=[{"role": "user", "content": prompt}],
        drop_params=True,
        **sdk_transport_options(request_timeout, max_retries),
    )

    if not response:
        raise ValueError(f"[{llm_provider}] returned empty response")
    if not getattr(response, "choices", None):
        raise ValueError(f"[{llm_provider}] returned empty response")

    return _extract_chat_completion_text(response, llm_provider)
