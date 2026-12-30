"""Ordered material source declarations, independent of network clients and UI."""

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class MaterialProviderSpec:
    provider_id: str
    group: str
    default_label: str
    key_list_field: str = ""
    label_key: str = ""
    cli_supported: bool = True
    featured: bool = False


MATERIAL_PROVIDER_REGISTRY = (
    MaterialProviderSpec("pexels", "stock_video", "Pexels", "pexels_api_keys"),
    MaterialProviderSpec("pixabay", "stock_video", "Pixabay", "pixabay_api_keys"),
    MaterialProviderSpec("coverr", "stock_video", "Coverr", "coverr_api_keys"),
    MaterialProviderSpec("aigei", "stock_video", "Aigei", label_key="Aigei"),
    MaterialProviderSpec("metaso_minimax", "ai_video", "Metaso · MiniMax H3", label_key="Metaso MiniMax H3", featured=True),
    MaterialProviderSpec("ofox", "ai_video", "OfoxAI", featured=True),
    MaterialProviderSpec(
        "loomloom", "ai_video", "Shengsuan Cloud",
        label_key="Shengsuan Cloud AI Video", cli_supported=False, featured=True,
    ),
    MaterialProviderSpec(
        "volcengine_seedance", "ai_video", "Volcengine Ark · Seedance",
        label_key="Volcano Engine Seedance", featured=True,
    ),
    MaterialProviderSpec("infistar", "ai_video", "Infistar", label_key="Infistar AI Video"),
    MaterialProviderSpec("modelflare", "ai_video", "Modelflare", featured=True),
    MaterialProviderSpec("hiapi", "ai_video", "HiAPI", featured=True),
    MaterialProviderSpec("jalapeno", "ai_video", "Jalapeno Cloud", featured=True),
    MaterialProviderSpec("hotapi", "ai_video", "HotAPI", featured=True),
    MaterialProviderSpec("wavespeed", "ai_video", "WaveSpeed", "wavespeed_api_keys"),
    MaterialProviderSpec("muapi", "ai_video", "MuAPI"),
    MaterialProviderSpec("comfyui_wan", "ai_video", "Local Wan 2.2 (ComfyUI)"),
    MaterialProviderSpec("useapi", "ai_video", "useapi.net AI Video", label_key="useapi.net AI Video"),
    MaterialProviderSpec("yir", "ai_video", "Yir AI Video", label_key="Yir AI Video"),
    MaterialProviderSpec("pixelrouter", "ai_video", "Pixel Router AI Video", label_key="Pixel Router AI Video"),
    MaterialProviderSpec("martllm", "ai_video", "MartLLM AI Video", label_key="MartLLM AI Video"),
    MaterialProviderSpec(
        "imagineart", "ai_video", "ImagineArt AI Video", label_key="ImagineArt AI Video",
    ),
    MaterialProviderSpec("loopling", "ai_video", "loopling"),
    MaterialProviderSpec(
        "beatapi", "ai_video", "BeatAPI AI Video", label_key="BeatAPI AI Video",
    ),
    MaterialProviderSpec(
        "studiorouter", "ai_video", "Studio Router AI Video", label_key="Studio Router AI Video",
    ),
    MaterialProviderSpec(
        "openai_image", "ai_image", "OpenAI-compatible Image API",
        label_key="OpenAI Compatible Text-to-Image",
    ),
    MaterialProviderSpec("codex_image", "ai_image", "OpenAI Codex Images", label_key="codex.image.label"),
    MaterialProviderSpec("useapi_image", "ai_image", "useapi.net AI Image", label_key="useapi.net AI Image"),
    MaterialProviderSpec("clipcloud_image", "ai_image", "ClipCloud AI Images", label_key="ClipCloud AI Images"),
    MaterialProviderSpec("fooocus", "ai_image", "Local Fooocus model (ComfyUI)"),
    MaterialProviderSpec("local", "local", "Local Files", label_key="Local file"),
)

MATERIAL_PROVIDERS = {spec.provider_id: spec for spec in MATERIAL_PROVIDER_REGISTRY}
if len(MATERIAL_PROVIDERS) != len(MATERIAL_PROVIDER_REGISTRY):
    raise RuntimeError("duplicate material provider id")

# WebUI 组内优先展示推荐服务商，同一优先级沿用注册顺序，CLI 保持原顺序。
_DISPLAY_ORDER = sorted(MATERIAL_PROVIDER_REGISTRY, key=lambda spec: not spec.featured)
VIDEO_SOURCE_GROUPS = {
    group: tuple(spec.provider_id for spec in _DISPLAY_ORDER if spec.group == group)
    for group in dict.fromkeys(spec.group for spec in MATERIAL_PROVIDER_REGISTRY)
}
SUPPORTED_VIDEO_SOURCES = frozenset(MATERIAL_PROVIDERS)
CLI_VIDEO_SOURCES = tuple(
    spec.provider_id for spec in MATERIAL_PROVIDER_REGISTRY if spec.cli_supported
)
# These two sources use separate task workflows rather than the material downloader.
MATERIAL_DOWNLOAD_SOURCES = SUPPORTED_VIDEO_SOURCES - {"local", "loomloom"}


def material_provider_labels(translate):
    return {
        spec.provider_id: (translate(spec.label_key) or spec.default_label)
        if spec.label_key else spec.default_label
        for spec in MATERIAL_PROVIDER_REGISTRY
    }
