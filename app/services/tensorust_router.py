"""Optional per-prompt model routing with the Tensorust spend router.

Off unless `tensorust_router_models` lists candidates as "<llm_provider>:<model_name>".
Before each LLM request the router (https://router.tensorust.com) picks the candidate
predicted to keep answer quality at the lowest list price, and the request goes to that
provider with the key already set for it in config.toml. The configured provider and
model are always a candidate. Only the prompt text and the candidate model names are
sent to the router, never provider keys. Any router error leaves the request on the
configured provider.

Without `tensorust_router_api_key` the router runs as a rate-limited free demo. With a
key, the token usage of each Chat Completions response is reported and Tensorust bills
20% of the measured savings (no savings, no fee).
"""

from dataclasses import dataclass
from typing import Any, Mapping

from loguru import logger

from app.models.llm_provider import DEFAULT_LLM_PROVIDER_ID, get_llm_provider

ROUTER_TIMEOUT_SECONDS = 5.0


@dataclass(frozen=True)
class RoutedRequest:
    app_config: dict
    decision_id: str
    router: Any


def parse_candidates(value) -> list[tuple[str, str]]:
    """Read "<llm_provider>:<model_name>" entries; skip malformed ones and unknown
    providers."""
    if isinstance(value, str):
        value = [value]
    candidates: list[tuple[str, str]] = []
    for entry in value or []:
        provider_id, sep, model_name = str(entry).strip().partition(":")
        provider_id, model_name = provider_id.strip().lower(), model_name.strip()
        if not sep or not model_name or get_llm_provider(provider_id) is None:
            logger.warning(
                f"tensorust router: ignoring candidate '{entry}' (expected '<llm_provider>:<model_name>')"
            )
            continue
        if (provider_id, model_name) not in candidates:
            candidates.append((provider_id, model_name))
    return candidates


def route(prompt: str, app_config: Mapping) -> RoutedRequest | None:
    """Pick the provider and model for this prompt, or None to keep the configured ones."""
    candidates = parse_candidates(app_config.get("tensorust_router_models"))
    if not candidates:
        return None
    provider_id = str(app_config.get("llm_provider", DEFAULT_LLM_PROVIDER_ID)).lower()
    provider = get_llm_provider(provider_id)
    configured = (
        provider.resolve_model_name(
            app_config.get(provider.config_key("model_name"), "")
        )
        if provider
        else ""
    )
    if configured and (provider_id, configured) not in candidates:
        candidates.insert(0, (provider_id, configured))
    models = [model_name for _, model_name in candidates]
    try:
        from tensorust import Router, TensorustError

        router = Router(
            api_key=app_config.get("tensorust_router_api_key") or None,
            timeout=ROUTER_TIMEOUT_SECONDS,
        )
        messages = [{"role": "user", "content": prompt}]
        try:
            decision = router.route(
                messages, models=models, baseline=configured or models[0]
            )
        except TensorustError as e:
            # The router may have no price for the configured model; compare the
            # candidates against the first other one instead.
            others = [m for m in models if m != configured]
            if (
                e.status != 400
                or "baseline" not in str(e)
                or not configured
                or not others
            ):
                raise
            decision = router.route(messages, models=models, baseline=others[0])
    except Exception as e:
        logger.warning(f"tensorust router unavailable, keeping {provider_id}: {e}")
        return None
    chosen = next(
        (c for c in candidates if c[1] == decision.get("requested_model")), None
    )
    if chosen is None:
        return None
    routed = dict(app_config)
    routed["llm_provider"] = chosen[0]
    routed[get_llm_provider(chosen[0]).config_key("model_name")] = chosen[1]
    logger.info(
        f"tensorust router: {chosen[0]}:{chosen[1]} "
        f"(estimated saving ${decision.get('est_savings_usd', 0)} vs {decision.get('baseline')})"
    )
    return RoutedRequest(routed, str(decision.get("decision_id", "")), router)


def report_usage(request: RoutedRequest | None, usage) -> None:
    """Report the tokens a routed response used, so the saving is measured.

    Needs a router API key; the keyless demo has nothing to bill.
    """
    if (
        request is None
        or usage is None
        or not request.decision_id
        or not getattr(request.router, "has_key", False)
    ):
        return
    input_tokens = getattr(usage, "prompt_tokens", None) or getattr(
        usage, "input_tokens", None
    )
    output_tokens = getattr(usage, "completion_tokens", None) or getattr(
        usage, "output_tokens", None
    )
    if input_tokens is None or output_tokens is None:
        return
    try:
        request.router.report_usage(
            request.decision_id, int(input_tokens), int(output_tokens)
        )
    except Exception as e:
        logger.warning(f"tensorust router: usage report failed: {e}")
