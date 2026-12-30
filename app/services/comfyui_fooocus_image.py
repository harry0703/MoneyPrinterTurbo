"""Still images from a Fooocus SDXL checkpoint, run through the user's ComfyUI.

Fooocus itself has no HTTP API, so ComfyUI loads its checkpoint (point
``extra_model_paths.yaml`` at the Fooocus models folder). Fooocus prompt
expansion and styles are therefore not applied.
"""

import random
import uuid

from app.config import config
from app.models.schema import MaterialInfo, VideoAspect
from app.providers.material import image
from app.services import comfyui_wan_video as comfy
from app.services import generation_progress

PROVIDER = "fooocus"
DEFAULT_CHECKPOINT = "realisticStockPhoto_v20.safetensors"
DEFAULT_PROMPT_SUFFIX = "realistic photograph, natural light, sharp focus"
NEGATIVE_PROMPT = "blurry, deformed, extra limbs, bad hands, text, watermark, cartoon, painting"
SIZES = {
    VideoAspect.portrait: (768, 1344),
    VideoAspect.landscape: (1344, 768),
    VideoAspect.square: (1024, 1024),
}


class FooocusImageError(image.OpenAIImagePaidResultError):
    """Shares the image sources' stop-the-task handling. Nothing is billed."""


def is_enabled(settings=None):
    return comfy.is_enabled(settings)


def _setting(name, default):
    return str(config.app.get(f"fooocus_{name}", "") or "").strip() or default


def build_workflow(prompt, width, height, seed):
    def node(class_type, **inputs):
        return {"class_type": class_type, "inputs": inputs}

    return {
        "model": node("CheckpointLoaderSimple", ckpt_name=_setting("checkpoint", DEFAULT_CHECKPOINT)),
        "pos": node("CLIPTextEncode", text=prompt, clip=["model", 1]),
        "neg": node("CLIPTextEncode", text=NEGATIVE_PROMPT, clip=["model", 1]),
        "latent": node("EmptyLatentImage", width=width, height=height, batch_size=1),
        # Sampler, scheduler, steps and CFG follow Fooocus's quality defaults.
        "sample": node("KSampler", model=["model", 0], positive=["pos", 0], negative=["neg", 0],
                       latent_image=["latent", 0], seed=seed, steps=30, cfg=4.0,
                       sampler_name="dpmpp_2m_sde_gpu", scheduler="karras", denoise=1.0),
        "decode": node("VAEDecode", samples=["sample", 0], vae=["model", 2]),
        "save": node("SaveImage", images=["decode", 0], filename_prefix="moneyprinter_fooocus"),
    }


def _output_file(entry):
    for output in (entry.get("outputs") or {}).values():
        for item in output.get("images") or []:
            if str(item.get("filename", "")).endswith(".png"):
                return {key: item.get(key, "") for key in ("filename", "subfolder", "type")}
    raise FooocusImageError("ComfyUI finished without a PNG output")


def generate_images(search_term, minimum_duration, video_aspect, save_dir):
    term = (search_term or "").strip()
    if not term:
        return []
    width, height = SIZES[VideoAspect(video_aspect)]
    prompt = f"{term}, {_setting('prompt_suffix', DEFAULT_PROMPT_SUFFIX)}"
    workflow = build_workflow(prompt, width, height, random.randrange(2**48))
    try:
        generation_progress.submitting(PROVIDER)
        body = comfy._request(
            "POST", "/prompt", json={"prompt": workflow, "client_id": uuid.uuid4().hex}
        ).json()
        prompt_id = str(body.get("prompt_id") or "")
        if not prompt_id:
            raise FooocusImageError(f"ComfyUI rejected the workflow: {str(body)[:500]}")
        entry = comfy._wait(prompt_id, PROVIDER)
        generation_progress.downloading()
        content = comfy._request("GET", "/view", params=_output_file(entry)).content
    except comfy.ComfyUIWanError as exc:
        raise FooocusImageError(str(exc)) from exc
    if not content:
        raise FooocusImageError("ComfyUI returned an empty image")
    path, width, height = image._save_openai_image_file(content, save_dir)

    item = MaterialInfo()
    item.provider = PROVIDER
    item.url = path
    item.duration = minimum_duration
    item.source_info = {
        "provider": PROVIDER,
        "search_term": term,
        "asset_id": prompt_id,
        "rendition": {"id": _setting("checkpoint", DEFAULT_CHECKPOINT), "width": width, "height": height},
    }
    return [item]
