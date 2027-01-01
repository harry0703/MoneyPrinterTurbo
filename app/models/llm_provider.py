"""Ordered registry for built-in LLM providers."""

from importlib import import_module

from app.providers.llm.definitions import (
    moonshot,
    kimi_code,
    openai,
    openai_codex,
    openai_chatgpt,
    anthropic,
    gemini,
    shengsuanyun,
    muse_spark,
    deepseek,
    qwen,
    azure,
    volcengine,
    grok,
    minimax,
    mimo,
    hiapi,
    hotapi,
    a6api,
    apixo,
    apinebula,
    jalapeno,
    modelflare,
    modelgo,
    infistar,
    apimart,
    cloudflare,
    modelscope,
    aihubmix,
    aimlapi,
    evolink,
    openrouter,
    api_route,
    fluxionai,
    cheaperinference,
    requesty,
    futureinfra,
    opper,
    onomeo,
    empiriolabs,
    runcrate,
    cloudgpu,
    cheapaimodel,
    uberllm,
    atmorouter,
    teamorouter,
    trustedrouter,
    llmtr,
    worldrouter,
    impact_relay,
    brocoding,
    inference_net,
    airub,
    bf16,
    kunavo,
    ruapi,
    infer,
    fluence,
    atlara,
    hopscotch,
    beatapi,
    droprouter,
    sidehop,
    gutsverse,
    aigrow,
    bullmodel,
    scenepond,
    haryai,
    xindu,
    ainestra,
    voight,
    flatkey,
    builditomi,
    scrokroad,
    wafer,
    aiapi_network,
    quicksilverpro,
    ollama,
    rapid_mlx,
    dory2_metal,
    claude_code,
    oneapi,
    litellm,
    groq,
    pollinations,
    supertoken,
)
from app.providers.llm.spec import LLMProviderSpec


# 88api 以数字开头，无法直接用 import 语句导入同名模块。
api88 = import_module("app.providers.llm.definitions.88api")

DEFAULT_LLM_PROVIDER_ID = "moonshot"


# 常用分组只影响展示，聚合平台仍按 gateway 注册。
_FEATURED_GATEWAYS = (
    apimart.PROVIDER,
    modelgo.PROVIDER,
    modelflare.PROVIDER,
    jalapeno.PROVIDER,
    hiapi.PROVIDER,
    hotapi.PROVIDER,
    api88.PROVIDER,
    a6api.PROVIDER,
)
FEATURED_LLM_GATEWAY_IDS = frozenset(provider.provider_id for provider in _FEATURED_GATEWAYS)


# Order is the product's WebUI order. Add a provider module and explicitly register it.
_PROVIDER_ENTRIES = (
    # 推荐 Provider
    (moonshot.PROVIDER, "official"),
    (kimi_code.PROVIDER, "account"),
    # 常用 API
    (openai.PROVIDER, "official"),
    (openai_codex.PROVIDER, "account"),
    (openai_chatgpt.PROVIDER, "account"),
    (anthropic.PROVIDER, "official"),
    (gemini.PROVIDER, "official"),
    (shengsuanyun.PROVIDER, "official"),
    (volcengine.PROVIDER, "official"),
    *((provider, "gateway") for provider in _FEATURED_GATEWAYS),
    (muse_spark.PROVIDER, "official"),
    (deepseek.PROVIDER, "official"),
    (qwen.PROVIDER, "official"),
    (azure.PROVIDER, "official"),
    (grok.PROVIDER, "official"),
    (minimax.PROVIDER, "official"),
    (mimo.PROVIDER, "official"),
    # 聚合与统一接入平台
    (apixo.PROVIDER, "gateway"),
    (apinebula.PROVIDER, "gateway"),
    (infistar.PROVIDER, "gateway"),
    (cloudflare.PROVIDER, "gateway"),
    (modelscope.PROVIDER, "gateway"),
    (aihubmix.PROVIDER, "gateway"),
    (aimlapi.PROVIDER, "gateway"),
    (evolink.PROVIDER, "gateway"),
    (openrouter.PROVIDER, "gateway"),
    (api_route.PROVIDER, "gateway"),
    (fluxionai.PROVIDER, "gateway"),
    (cheaperinference.PROVIDER, "gateway"),
    (requesty.PROVIDER, "gateway"),
    (futureinfra.PROVIDER, "gateway"),
    (opper.PROVIDER, "gateway"),
    (onomeo.PROVIDER, "gateway"),
    (empiriolabs.PROVIDER, "gateway"),
    (runcrate.PROVIDER, "gateway"),
    (cloudgpu.PROVIDER, "gateway"),
    (cheapaimodel.PROVIDER, "gateway"),
    (uberllm.PROVIDER, "gateway"),
    (atmorouter.PROVIDER, "gateway"),
    (teamorouter.PROVIDER, "gateway"),
    (trustedrouter.PROVIDER, "gateway"),
    (llmtr.PROVIDER, "gateway"),
    (worldrouter.PROVIDER, "gateway"),
    (impact_relay.PROVIDER, "gateway"),
    (brocoding.PROVIDER, "gateway"),
    (inference_net.PROVIDER, "gateway"),
    (airub.PROVIDER, "gateway"),
    (bf16.PROVIDER, "gateway"),
    (kunavo.PROVIDER, "gateway"),
    (ruapi.PROVIDER, "gateway"),
    (infer.PROVIDER, "gateway"),
    (fluence.PROVIDER, "gateway"),
    (atlara.PROVIDER, "gateway"),
    (hopscotch.PROVIDER, "gateway"),
    (beatapi.PROVIDER, "gateway"),
    (droprouter.PROVIDER, "gateway"),
    (sidehop.PROVIDER, "gateway"),
    (gutsverse.PROVIDER, "gateway"),
    (aigrow.PROVIDER, "gateway"),
    (bullmodel.PROVIDER, "gateway"),
    (scenepond.PROVIDER, "gateway"),
    (haryai.PROVIDER, "gateway"),
    (xindu.PROVIDER, "gateway"),
    (ainestra.PROVIDER, "gateway"),
    (voight.PROVIDER, "gateway"),
    (flatkey.PROVIDER, "gateway"),
    (builditomi.PROVIDER, "gateway"),
    (scrokroad.PROVIDER, "gateway"),
    (wafer.PROVIDER, "gateway"),
    (aiapi_network.PROVIDER, "gateway"),
    (quicksilverpro.PROVIDER, "gateway"),
    # 本地部署与通用网关
    (ollama.PROVIDER, "local"),
    (rapid_mlx.PROVIDER, "local"),
    (dory2_metal.PROVIDER, "local"),
    (claude_code.PROVIDER, "account"),
    (oneapi.PROVIDER, "local"),
    (litellm.PROVIDER, "local"),
    # 其它推理与公共服务
    (groq.PROVIDER, "official"),
    (pollinations.PROVIDER, "gateway"),
    (supertoken.PROVIDER, "gateway"),
)

LLM_PROVIDER_REGISTRY = tuple(provider for provider, _ in _PROVIDER_ENTRIES)
LLM_PROVIDER_CATEGORIES = {
    provider.provider_id: category for provider, category in _PROVIDER_ENTRIES
}

LLM_PROVIDERS = {provider.provider_id: provider for provider in LLM_PROVIDER_REGISTRY}

if len(LLM_PROVIDERS) != len(LLM_PROVIDER_REGISTRY):
    raise RuntimeError("duplicate LLM provider id in registry")


def get_llm_provider(provider_id: str) -> LLMProviderSpec | None:
    return LLM_PROVIDERS.get((provider_id or "").lower())


def normalize_provider_override(value: str | None, default_value: str | None) -> str:
    """
    只保留与 Registry 默认值不同的用户覆盖值。

    WebUI 需要把默认值展示在输入框中，但不能因此把默认值固化到 config.toml；
    否则后续升级 Registry 默认模型或地址时，旧配置会继续覆盖新默认值。
    """
    normalized_value = (value or "").strip()
    normalized_default = (default_value or "").strip()
    if normalized_value == normalized_default:
        return ""
    return normalized_value
