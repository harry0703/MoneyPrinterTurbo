"""Shared WebUI credential resolution for LoomLoom script and video."""

import hashlib
import json

from app.config import config
from app.services import loomloom


def effective_loomloom_api_token():
    """读取 WebUI 尚未落盘或 config.toml 中的胜算云 API Key。"""
    app_config_snapshot = config.snapshot_config_with_pending(config.app)
    return loomloom.resolve_api_token(app_config_snapshot)


def loomloom_account_signature(token, *, values=None):
    """服务地址和凭据共同隔离模型目录及文案、视频报价，不能跨端点复用已确认状态。"""
    if values is None:
        values = config.snapshot_config_with_pending(config.app)
    base_url = str(values.get("loomloom_base_url") or loomloom.DEFAULT_BASE_URL).strip().rstrip("/")
    payload = json.dumps([base_url, str(token or "").strip()])
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()
