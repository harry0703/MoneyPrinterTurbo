"""按段付费素材的本地规格与确认所绑定的供应商配置。"""

import hashlib
import json
import math

from app.config import config
from app.providers.material import wavespeed
from app.services import clipcloud
from app.providers.material.common import normalize_api_keys
from app.services import genmagic, loopling_video, metaso_minimax, muapi, ofox, useapi, volcengine_seedance


def coverage_reached(covered_seconds: float, required_seconds: float) -> bool:
    """只忽略纳秒量级的浮点舍入误差，实际素材不足时仍需补齐。"""
    return covered_seconds >= required_seconds or (
        covered_seconds > 0
        and math.isclose(covered_seconds, required_seconds, rel_tol=0.0, abs_tol=1e-9)
    )


def required_clip_count(required_seconds: float, seconds_per_clip: float) -> int:
    """用后台相同的覆盖规则估算最少需要的素材段数。"""
    complete = math.floor(required_seconds / seconds_per_clip)
    if not coverage_reached(complete * seconds_per_clip, required_seconds):
        complete += 1
    return max(1, complete)


def planned_source_duration(source, clip_duration, settings):
    """按供应商的实际请求规格估算源素材时长。"""
    if source == "useapi":
        return useapi.request_duration(useapi.model_id(settings), clip_duration)
    if source == "wavespeed":
        bounds = wavespeed.duration_bounds(wavespeed.model_id(settings), settings)
    elif source == "volcengine_seedance":
        bounds = volcengine_seedance._duration_bounds(settings)
    elif source == "ofox":
        bounds = ofox._duration_bounds(settings)
    elif source == "muapi":
        bounds = muapi._duration_bounds(settings)
    elif source == "metaso_minimax":
        return metaso_minimax._normalize_duration(clip_duration)[1]
    else:
        # 图片素材在本地按选择的片段时长渲染成视频；loopling 的片段时长即所选模型的固定时长。
        return clip_duration
    minimum, maximum = bounds
    return min(max(clip_duration, minimum), maximum)


def _wavespeed_credentials(settings):
    return normalize_api_keys(settings.get("wavespeed_api_keys"))


_CHARGE_SETTINGS = {
    "wavespeed": (_wavespeed_credentials, (
        "wavespeed_text_to_video_model", "wavespeed_min_duration", "wavespeed_max_duration",
    )),
    "volcengine_seedance": (volcengine_seedance.get_api_key, (
        "volcengine_seedance_base_url", "volcengine_seedance_model", "volcengine_seedance_resolution",
        "volcengine_seedance_min_duration", "volcengine_seedance_max_duration",
    )),
    "ofox": (ofox.get_api_key, (
        "ofox_base_url", "ofox_text_to_video_model", "ofox_resolution", "ofox_provider",
        "ofox_min_duration", "ofox_max_duration",
    )),
    "metaso_minimax": (metaso_minimax.get_api_key, (
        "metaso_minimax_base_url", "metaso_minimax_resolution",
    )),
    "muapi": (muapi.get_api_key, (
        "muapi_base_url", "muapi_video_endpoint", "muapi_resolution",
        "muapi_min_duration", "muapi_max_duration",
    )),
    "genmagic": (genmagic.get_api_key, (
        "genmagic_base_url", "genmagic_video_model", "genmagic_resolution",
    )),
    "useapi": (useapi.get_api_key, (
        "useapi_video_model", "useapi_resolution", "useapi_upscale",
    )),
    "useapi_image": (useapi.get_api_key, ("useapi_image_model",)),
    "clipcloud_image": (clipcloud.get_api_key, ("clipcloud_style",)),
    "loopling": (loopling_video.get_api_key, ("loopling_video_model",)),
}


def charge_signature(source, settings=None):
    """只传递摘要，供表单提交和后台开始运行时核对账号、模型及计费规格。"""
    settings = config.app if settings is None else settings
    credentials, fields = _CHARGE_SETTINGS[source]
    payload = [source, credentials(settings), {key: settings.get(key) for key in fields}]
    return hashlib.sha256(json.dumps(payload, sort_keys=True, default=str).encode()).hexdigest()
