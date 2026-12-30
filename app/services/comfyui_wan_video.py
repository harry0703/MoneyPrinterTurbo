"""Wan 2.2 TI2V-5B text-to-video through a ComfyUI server that the user runs.

Generation is local and free, so there is no charge confirmation. One clip can
take many minutes on a small GPU, hence the long default timeout.
"""

import math
import random
import time
import uuid
from pathlib import Path

import requests
from loguru import logger

from app.config import config
from app.models.schema import MaterialInfo, VideoAspect
from app.services import generation_progress

PROVIDER = "comfyui_wan"
FPS = 24
DEFAULT_UNET = "wan2.2_ti2v_5B_fp16.safetensors"
DEFAULT_CLIP = "umt5_xxl_fp8_e4m3fn_scaled.safetensors"
DEFAULT_VAE = "wan2.2_vae.safetensors"
DEFAULT_BASE_URL = "http://127.0.0.1:8188"
DEFAULT_PROMPT_SUFFIX = "cinematic, natural motion, sharp focus"
NEGATIVE_PROMPT = "blurry, distorted face, deformed hands, extra limbs, flicker, text, watermark"
# Width and height must be multiples of 32 for Wan22ImageToVideoLatent.
SIZES = {
    VideoAspect.portrait: (480, 832),
    VideoAspect.landscape: (832, 480),
    VideoAspect.square: (640, 640),
}


class ComfyUIWanError(RuntimeError):
    def __init__(self, message, task_id=""):
        super().__init__(message)
        self.task_id = task_id


def _setting(name, default, settings=None):
    values = config.app if settings is None else settings
    return str(values.get(f"comfyui_wan_{name}", "") or "").strip() or default


def is_enabled(settings=None):
    return bool(_setting("base_url", "", settings))


def base_url():
    url = _setting("base_url", "").rstrip("/")
    if not url.startswith(("http://", "https://")):
        raise ComfyUIWanError(
            f"Set comfyui_wan_base_url to your ComfyUI address, e.g. {DEFAULT_BASE_URL}"
        )
    return url


def _number(name, default, low, high):
    try:
        value = float(_setting(name, default))
    except ValueError:
        return default
    return min(high, max(low, value)) if math.isfinite(value) else default


def _request(method, path, **kwargs):
    kwargs.setdefault("timeout", (10, 120))
    try:
        response = requests.request(method, f"{base_url()}{path}", **kwargs)
    except requests.RequestException as exc:
        raise ComfyUIWanError(
            f"cannot reach ComfyUI at {base_url()} ({type(exc).__name__}). Is it running?"
        ) from exc
    if not response.ok:
        raise ComfyUIWanError(
            f"ComfyUI returned HTTP {response.status_code}: {response.text[:500]}"
        )
    return response


def check_server():
    """Fail early, before the script and voiceover are generated."""
    _request("GET", "/system_stats", timeout=(5, 30))


def build_workflow(prompt, width, height, seconds, seed):
    def node(class_type, **inputs):
        return {"class_type": class_type, "inputs": inputs}

    return {
        "unet": node("UNETLoader", unet_name=_setting("unet", DEFAULT_UNET), weight_dtype="default"),
        "clip": node("CLIPLoader", clip_name=_setting("clip", DEFAULT_CLIP), type="wan"),
        "vae": node("VAELoader", vae_name=_setting("vae", DEFAULT_VAE)),
        "pos": node("CLIPTextEncode", text=prompt, clip=["clip", 0]),
        "neg": node("CLIPTextEncode", text=NEGATIVE_PROMPT, clip=["clip", 0]),
        # Frame count must be 4n+1; FPS * whole seconds + 1 always is.
        "latent": node("Wan22ImageToVideoLatent", vae=["vae", 0], width=width, height=height,
                       length=FPS * seconds + 1, batch_size=1),
        "shift": node("ModelSamplingSD3", model=["unet", 0], shift=8.0),
        "sample": node("KSampler", model=["shift", 0], positive=["pos", 0], negative=["neg", 0],
                       latent_image=["latent", 0], seed=seed,
                       steps=int(_number("steps", 20, 1, 60)), cfg=_number("cfg", 5.0, 1.0, 20.0),
                       sampler_name="uni_pc", scheduler="simple", denoise=1.0),
        "decode": node("VAEDecodeTiled", samples=["sample", 0], vae=["vae", 0], tile_size=256,
                       overlap=64, temporal_size=16, temporal_overlap=4),
        "video": node("CreateVideo", images=["decode", 0], fps=FPS),
        "save": node("SaveVideo", video=["video", 0], filename_prefix="moneyprinter_wan",
                     format="mp4", codec="h264"),
    }


def _cancel(prompt_id):
    """Best effort: do not leave the GPU busy with a clip nobody will collect."""
    for path, body in (("/queue", {"delete": [prompt_id]}), ("/interrupt", {"prompt_id": prompt_id})):
        try:
            _request("POST", path, json=body, timeout=(5, 15))
        except ComfyUIWanError as exc:
            logger.warning(f"could not cancel ComfyUI prompt {prompt_id}: {exc}")


def _wait(prompt_id, provider=PROVIDER):
    deadline = time.monotonic() + _number("run_timeout", 3600, 60, 21600)
    interval = _number("poll_interval", 5, 1, 60)
    failures = 0
    while time.monotonic() < deadline:
        try:
            entry = _request("GET", f"/history/{prompt_id}").json().get(prompt_id)
            failures = 0
        except (ComfyUIWanError, ValueError) as exc:
            # ComfyUI can stall while it loads several GB of weights.
            failures += 1
            if failures >= 10:
                raise ComfyUIWanError(f"lost contact with ComfyUI: {exc}", prompt_id) from exc
            entry = None
        if entry:
            status = entry.get("status") or {}
            if status.get("status_str") == "error":
                detail = next(
                    (data.get("exception_message") for kind, data in status.get("messages", [])
                     if kind == "execution_error"),
                    "see the ComfyUI console",
                )
                raise ComfyUIWanError(f"ComfyUI generation failed: {str(detail)[:500]}", prompt_id)
            return entry
        generation_progress.remote(provider, prompt_id, "running")
        time.sleep(interval)
    _cancel(prompt_id)
    raise ComfyUIWanError("ComfyUI generation timed out (comfyui_wan_run_timeout)", prompt_id)


def _output_file(entry, prompt_id):
    for output in (entry.get("outputs") or {}).values():
        for items in output.values():
            for item in items if isinstance(items, list) else []:
                if isinstance(item, dict) and str(item.get("filename", "")).endswith(".mp4"):
                    return {key: item.get(key, "") for key in ("filename", "subfolder", "type")}
    raise ComfyUIWanError("ComfyUI finished without an MP4 output", prompt_id)


def generate_video(search_term, video_aspect, output_dir, seconds=3):
    term = (search_term or "").strip()
    if not term:
        raise ComfyUIWanError("Wan video prompt must not be empty")
    seconds = max(1, min(5, int(seconds)))
    width, height = SIZES[VideoAspect(video_aspect)]
    prompt = f"{term}, {_setting('prompt_suffix', DEFAULT_PROMPT_SUFFIX)}"
    workflow = build_workflow(prompt, width, height, seconds, random.randrange(2**48))

    generation_progress.submitting(PROVIDER)
    body = _request("POST", "/prompt", json={"prompt": workflow, "client_id": uuid.uuid4().hex}).json()
    prompt_id = str(body.get("prompt_id") or "")
    if not prompt_id:
        raise ComfyUIWanError(f"ComfyUI rejected the workflow: {str(body)[:500]}")
    logger.info(f"Wan clip queued in ComfyUI: id={prompt_id}, {width}x{height}, {seconds}s, {term!r}")
    started = time.monotonic()
    entry = _wait(prompt_id)

    generation_progress.downloading()
    content = _request("GET", "/view", params=_output_file(entry, prompt_id), timeout=(10, 300)).content
    if not content:
        raise ComfyUIWanError("ComfyUI returned an empty video", prompt_id)
    path = Path(output_dir) / f"comfyui-wan-{uuid.uuid4().hex}.mp4"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content)
    logger.success(f"Wan clip ready in {(time.monotonic() - started) / 60:.1f} min: {path.name}")
    return MaterialInfo(
        provider=PROVIDER,
        url=str(path),
        duration=seconds,
        source_info={
            "provider": PROVIDER,
            "search_term": term,
            "asset_id": prompt_id,
            "rendition": {"id": _setting("unet", DEFAULT_UNET), "width": width, "height": height},
        },
    )
