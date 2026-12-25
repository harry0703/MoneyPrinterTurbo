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
    sidehop,
    gutsverse,
    aigrow,
    bullmodel,
    scenepond,
    haryai,
    ollama,
    rapid_mlx,
    claude_code,
    oneapi,
    litellm,
    groq,
    pollinations,
)
from app.providers.llm.spec import LLMProviderSpec


# 88api 以数字开头，无法直接用 import 语句导入同名模块。
api88 = import_module("app.providers.llm.definitions.88api")

DEFAULT_LLM_PROVIDER_ID = "moonshot"


# Order is the product's WebUI order. Add a provider module and explicitly register it.
_PROVIDER_ENTRIES = (
    # 推荐 Provider
    (moonshot.PROVIDER, "official"),
    (kimi_code.PROVIDER, "account"),
    # 主流模型原厂与云厂商
    (openai.PROVIDER, "official"),
    (openai_codex.PROVIDER, "account"),
    (openai_chatgpt.PROVIDER, "account"),
    (anthropic.PROVIDER, "official"),
    (gemini.PROVIDER, "official"),
    (shengsuanyun.PROVIDER, "official"),
    (muse_spark.PROVIDER, "official"),
    (deepseek.PROVIDER, "official"),
    (qwen.PROVIDER, "official"),
    (azure.PROVIDER, "official"),
    (volcengine.PROVIDER, "official"),
    (grok.PROVIDER, "official"),
    (minimax.PROVIDER, "official"),
    (mimo.PROVIDER, "official"),
    # 聚合与统一接入平台
    (hiapi.PROVIDER, "gateway"),
    (api88.PROVIDER, "gateway"),
    (a6api.PROVIDER, "gateway"),
    (apixo.PROVIDER, "gateway"),
    (apinebula.PROVIDER, "gateway"),
    (jalapeno.PROVIDER, "gateway"),
    (modelflare.PROVIDER, "gateway"),
    (modelgo.PROVIDER, "gateway"),
    (infistar.PROVIDER, "gateway"),
    (apimart.PROVIDER, "gateway"),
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
    (sidehop.PROVIDER, "gateway"),
    (gutsverse.PROVIDER, "gateway"),
    (aigrow.PROVIDER, "gateway"),
    (bullmodel.PROVIDER, "gateway"),
    (scenepond.PROVIDER, "gateway"),
    (haryai.PROVIDER, "gateway"),
    # 本地部署与通用网关
    (ollama.PROVIDER, "local"),
    (rapid_mlx.PROVIDER, "local"),
    (claude_code.PROVIDER, "account"),
    (oneapi.PROVIDER, "local"),
    (litellm.PROVIDER, "local"),
    # 其它推理与公共服务
    (groq.PROVIDER, "official"),
    (pollinations.PROVIDER, "gateway"),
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
