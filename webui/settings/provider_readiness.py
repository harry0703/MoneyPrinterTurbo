"""Local configuration readiness for the provider manager.

These checks never authenticate, refresh tokens, inspect model catalogs or probe a
provider. Eligibility means configuration is present, not that a remote call works.
"""

import shutil

from app.config import config
from app.models.llm_provider import LLM_PROVIDER_REGISTRY
from app.providers.material import image
from app.providers.material.common import normalize_api_keys
from app.providers.material.registry import MATERIAL_PROVIDER_REGISTRY
from app.services import (
    aigei,
    beatapi_video,
    clipcloud,
    comfyui_fooocus_image,
    comfyui_wan_video,
    hiapi_video,
    hotapi_video,
    infistar_video,
    jalapeno_video,
    modelflare_video,
    loomloom,
    loopling_video,
    metaso_minimax,
    muapi,
    ofox,
    useapi,
    volcengine_seedance,
    imagineart_video,
    studiorouter_video,
    yir_video,
    pixelrouter_video,
    martllm_video,
)


def _text(value):
    return str(value or "").strip()


CLAUDE_VERIFICATION_TTL = 300


def claude_cli_identity(settings):
    """Identify an executable and model without launching the CLI."""
    command = _text(settings.get("claude_code_cli_path")) or "claude"
    executable = shutil.which(command)
    if not executable:
        return None
    return (command, executable, _text(settings.get("claude_code_model_name")))


def claude_cli_status(settings, verification=None, *, now):
    identity = claude_cli_identity(settings)
    if identity is None:
        return "missing"
    if verification:
        verified_identity, verified_at = verification
        if (
            identity == verified_identity
            and 0 <= now - verified_at < CLAUDE_VERIFICATION_TTL
        ):
            return "verified"
    return "unverified"


def configured_llm_providers(settings, oauth_status, *, claude_verified=False):
    """Return registry IDs with locally configured required fields/credentials."""
    configured = []
    for provider in LLM_PROVIDER_REGISTRY:
        fields = tuple(
            settings.get(provider.config_key(suffix))
            for suffix in ("api_key", "model_name", "base_url")
        )
        if any(value is not None and not isinstance(value, str) for value in fields):
            continue
        key, saved_model, saved_base = (_text(value) for value in fields)
        model = provider.resolve_model_name(saved_model, saved_base)
        base = provider.resolve_base_url(saved_base)
        if provider.provider_id == "ollama":
            base = base or config.get_default_ollama_base_url()
        if provider.provider_id in {"openai_codex", "openai_chatgpt", "kimi_code"}:
            if not oauth_status.get(provider.provider_id, False):
                continue
        elif provider.provider_id == "claude_code":
            if not claude_verified or claude_cli_identity(settings) is None:
                continue
        elif not provider.requires_api_key and not (
            key
            or (saved_model and saved_model != provider.default_model)
            or (saved_base and saved_base != provider.effective_default_base_url)
        ):
            # Registry defaults alone do not demonstrate a configured local gateway.
            continue
        if provider.requires_api_key and not key:
            continue
        if provider.requires_model_name and not model:
            continue
        if provider.requires_base_url and not base:
            continue
        if any(
            field.required
            and not _text(
                settings.get(provider.config_key(field.config_suffix))
                or field.default_value
            )
            for field in provider.extra_fields
        ):
            continue
        configured.append(provider.provider_id)
    return tuple(configured)


def configured_material_providers(settings, groups, codex_connected=False):
    """Return configured providers per material category, preserving its order."""
    enabled = {
        spec.provider_id: bool(normalize_api_keys(settings.get(spec.key_list_field)))
        for spec in MATERIAL_PROVIDER_REGISTRY
        if spec.key_list_field
    }
    enabled.update(
        {
            "aigei": bool(aigei.api_key(settings)),
            "metaso_minimax": metaso_minimax.is_enabled(settings),
            "ofox": ofox.is_enabled(settings),
            "volcengine_seedance": volcengine_seedance.is_enabled(settings),
            "infistar": infistar_video.is_enabled(settings),
            "jalapeno": jalapeno_video.is_enabled(settings),
            "modelflare": bool(modelflare_video.get_api_key(settings)),
            "yir": bool(yir_video.get_api_key(settings)),
            "pixelrouter": bool(pixelrouter_video.get_api_key(settings)),
            "martllm": bool(martllm_video.get_api_key(settings)),
            "imagineart": bool(imagineart_video.get_api_key(settings)),
            "loopling": bool(loopling_video.get_api_key(settings)),
            "studiorouter": bool(studiorouter_video.get_api_key(settings)),
            "beatapi": bool(beatapi_video.get_api_key(settings)),
            "hiapi": bool(hiapi_video.get_api_key(settings)),
            "hotapi": bool(hotapi_video.get_api_key(settings)),
            "muapi": muapi.is_enabled(settings),
            "comfyui_wan": comfyui_wan_video.is_enabled(settings),
            "fooocus": comfyui_fooocus_image.is_enabled(settings),
            "useapi": useapi.is_enabled(settings),
            "useapi_image": useapi.is_enabled(settings),
            "clipcloud_image": clipcloud.is_enabled(settings),
            "openai_image": image.is_openai_image_enabled(settings),
            "codex_image": bool(
                codex_connected and _text(settings.get("codex_image_model_name"))
            ),
        }
    )
    try:
        loomloom.video_settings_from_mapping(settings)
    except (loomloom.LoomLoomConfigurationError, ValueError, TypeError):
        enabled["loomloom"] = False
    else:
        enabled["loomloom"] = True
    return {
        group: tuple(provider for provider in providers if enabled.get(provider, False))
        for group, providers in groups.items()
        if group != "local"
    }
