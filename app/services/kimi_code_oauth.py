"""
Kimi Code (Kimi subscription) OAuth device-flow support.

Kimi Code plan subscribers do not pay per token: they authenticate once in the
browser and third-party apps call the OpenAI-compatible coding endpoint with a
Bearer token. This module implements the device authorization grant used by
the Kimi Code CLI:

  1. POST {auth}/api/oauth/device_authorization  -> device_code + user_code
  2. user opens {site}/code/authorize_device?user_code=... and approves
  3. POST {auth}/api/oauth/token                 -> access_token (+ refresh_token)
  4. call {api}/usages, {api}/messages with the access token

Both regions are supported: China (auth.kimi.com / api.kimi.com) and Global
(auth.kimi.ai / api.kimi.ai). Token bundles are persisted in the app config so
a refresh survives restarts; access tokens expire after 15 minutes and are
renewed transparently with the stored refresh token.

Requests identify themselves genuinely as MoneyPrinterTurbo (X-Msh-* headers
and User-Agent), following Kimi's third-party guideline to keep the tool's
real client identity — the same shape CLIProxyAPI uses in production.
"""

import math
import threading
import time
import uuid

import requests
from loguru import logger

from app.utils.request_logging import trace_http_call

from app import __version__
from app.config import config

# Public OAuth client id shipped by the Kimi Code CLI. There is no third-party
# client registration today, so every integration with the device flow uses
# this id (CLIProxyAPI and many others do the same); what identifies the
# application is the genuine identity headers below, not the client id. A
# dedicated MoneyPrinterTurbo client id can be set later through the
# `kimi_code_client_id` config field once issued.
DEFAULT_CLIENT_ID = "17e5f671-d194-4dfb-9706-5516cb48c098"

DEFAULT_TIMEOUT_SECONDS = 300.0

_REGIONS = {
    "china": {
        "auth_base": "https://auth.kimi.com",
        "api_base": "https://api.kimi.com/coding/v1",
        "site_base": "https://www.kimi.com",
    },
    "global": {
        "auth_base": "https://auth.kimi.ai",
        "api_base": "https://api.kimi.ai/coding/v1",
        "site_base": "https://www.kimi.ai",
    },
}

# config.app keys used to persist the OAuth state
_K_REGION = "kimi_code_region"
_K_CLIENT_ID = "kimi_code_client_id"
_K_DEVICE_ID = "kimi_code_device_id"
_K_ACCESS = "kimi_code_access_token"
_K_REFRESH = "kimi_code_refresh_token"
_K_EXPIRES_AT = "kimi_code_token_expires_at"  # unix seconds (float)
_K_USER_CODE = "kimi_code_last_user_code"  # diagnostics only

# Refresh 60 seconds before actual expiry so a slow request never starts with
# a token that dies mid-flight.
_EXPIRY_MARGIN_SECONDS = 60.0

# Kimi 会轮换 refresh token，同一个旧 token 只能成功续期一次。并发请求必须
# 串行续期，否则第二个线程会拿着已轮换的旧 token 得到 invalid_grant。
_refresh_lock = threading.Lock()
# 网络请求不持有凭据锁；验证响应归属和写回必须在同一个临界区完成。
_credentials_lock = threading.RLock()
_authorization_generation = 0


def authorization_generation() -> int:
    """返回登录／断开版本，供在途授权响应检查是否仍属于当前账号状态。"""
    with _credentials_lock:
        return _authorization_generation


def _cfg(key, default=""):
    # 读路径必须合并排队中的非阻塞更新：视频任务持有配置锁期间，_set 的写入
    # 只进入队列，直接读 config.app 会看不到刚完成的登录或 refresh 结果，
    # 导致已授权被误判为未授权、或用已轮换的旧 refresh token 重复续期。
    snapshot = config.snapshot_config_with_pending(config.app)
    value = snapshot.get(key, default)
    return value if value is not None else default


def _set(key, value):
    # Queued non-blocking update; applied immediately when no video task holds
    # the config lock, otherwise applied when the running task releases it.
    config.update_config_nonblocking(config.app, key, value)


def client_id() -> str:
    return str(_cfg(_K_CLIENT_ID, "") or DEFAULT_CLIENT_ID)


def device_id() -> str:
    existing = str(_cfg(_K_DEVICE_ID, "")).strip()
    if existing:
        return existing
    new_id = str(uuid.uuid4())
    _set(_K_DEVICE_ID, new_id)
    return new_id


def region_ids() -> list[str]:
    return list(_REGIONS.keys())


def resolve_region(base_url: str | None = None) -> str:
    """Map an API base URL (or empty value) back to a region id."""
    url = (base_url or "").strip().lower()
    if "kimi.ai" in url:
        return "global"
    return "china"


def api_base_url(region: str) -> str:
    return _REGIONS[region]["api_base"]


def site_base_url(region: str) -> str:
    return _REGIONS[region]["site_base"]


def _identity_headers() -> dict:
    # 真实身份（对齐 Kimi 第三方指引与 CLIProxyAPI 的生产实践）：platform 与
    # 版本都是 MoneyPrinterTurbo 自己的，不伪装成 kimi_code_cli。
    return {
        "Content-Type": "application/x-www-form-urlencoded",
        "Accept": "application/json",
        "User-Agent": f"MoneyPrinterTurbo/{__version__}",
        "X-Msh-Platform": "MoneyPrinterTurbo",
        "X-Msh-Version": __version__,
        "X-Msh-Device-Name": "MoneyPrinterTurbo",
        "X-Msh-Device-Model": "MoneyPrinterTurbo",
        "X-Msh-Os-Version": "any",
        "X-Msh-Device-Id": device_id(),
    }


def api_headers() -> dict:
    """Identity headers for calls against the coding endpoint itself."""
    headers = _identity_headers()
    headers.pop("Content-Type", None)
    return headers


def request_device_code(region: str) -> dict:
    """Start a device authorization flow. Returns the raw provider payload."""
    if region not in _REGIONS:
        raise ValueError(f"kimi_code: unknown region '{region}'")
    url = f"{_REGIONS[region]['auth_base']}/api/oauth/device_authorization"
    response = trace_http_call(
        "POST", requests.post,
        url,
        headers=_identity_headers(),
        data={"client_id": client_id()},
        timeout=30,
        allow_redirects=False,
    )
    try:
        if response.status_code != 200:
            raise ValueError(
                f"kimi_code: device code request failed (HTTP {response.status_code})"
            )
        data = _json_or_raise(response, "device authorization")
    finally:
        response.close()
    for field in ("device_code", "user_code", "verification_uri_complete"):
        if not data.get(field):
            raise ValueError(f"kimi_code: device authorization missing '{field}'")
    _set(_K_USER_CODE, data["user_code"])
    return data


def _json_or_raise(response, what: str) -> dict:
    try:
        data = response.json()
    except ValueError:
        raise ValueError(
            f"kimi_code: {what} returned a non-JSON response "
            f"(HTTP {response.status_code})"
        ) from None
    if not isinstance(data, dict):
        raise ValueError(f"kimi_code: {what} returned an invalid response")
    return data


def poll_token(region: str, device_code: str) -> dict:
    """
    One poll of the token endpoint. Returns:
      - {"pending": True}                     — user has not approved yet
      - {"pending": True, "slow_down": True}  — server asks to poll slower
      - {"expired": True}                     — device code expired; restart
      - {"denied": True}                      — user declined the request
      - the token payload                     — approved
    """
    url = f"{_REGIONS[region]['auth_base']}/api/oauth/token"
    response = trace_http_call(
        "POST", requests.post,
        url,
        headers=_identity_headers(),
        data={
            "client_id": client_id(),
            "device_code": device_code,
            "grant_type": "urn:ietf:params:oauth:grant-type:device_code",
        },
        timeout=30,
        allow_redirects=False,
    )
    try:
        status = response.status_code
        if 300 <= status < 400:
            raise ValueError(f"kimi_code: token request rejected redirect (HTTP {status})")
        data = _json_or_raise(response, "token endpoint")
    finally:
        response.close()
    if status == 200 and isinstance(data.get("access_token"), str) and data["access_token"].strip():
        return data
    error = data.get("error", "")
    if error == "authorization_pending":
        return {"pending": True}
    if error == "slow_down":
        # RFC 8628 §3.5: keep polling, but increase the interval — this is a
        # rate hint, not a failure.
        return {"pending": True, "slow_down": True}
    if error == "expired_token":
        return {"expired": True}
    if error == "access_denied":
        return {"denied": True}
    # Never include arbitrary OAuth response bodies or echoed device codes.
    raise ValueError(f"kimi_code: token request failed (HTTP {status})")


def _refresh(region: str, refresh_token: str, *, timeout: float = 30) -> dict:
    url = f"{_REGIONS[region]['auth_base']}/api/oauth/token"
    try:
        response = trace_http_call(
            "POST", requests.post,
            url,
            headers=_identity_headers(),
            data={
                "client_id": client_id(),
                "refresh_token": refresh_token,
                "grant_type": "refresh_token",
            },
            timeout=timeout,
            allow_redirects=False,
        )
    except requests.RequestException as error:
        # Network exceptions may echo credentials or the request body.
        raise ValueError(
            f"kimi_code: token refresh failed ({type(error).__name__})"
        ) from None
    try:
        if response.status_code != 200:
            raise ValueError(
                f"kimi_code: token refresh failed (HTTP {response.status_code})"
            )
        try:
            data = response.json()
        except ValueError:
            raise ValueError("kimi_code: token refresh failed (invalid JSON)") from None
        if not isinstance(data, dict) or not isinstance(data.get("access_token"), str) or not data["access_token"].strip():
            raise ValueError("kimi_code: token refresh failed (missing access token)")
        return data
    finally:
        response.close()


def store_token_bundle(
    region: str,
    payload: dict,
    *,
    expected_generation: int | None = None,
    expected_refresh_token: str | None = None,
) -> None:
    """原子检查响应归属并保存凭据，避免旧响应恢复断开或覆盖新登录。"""
    global _authorization_generation
    access = payload["access_token"]
    expires_at = time.time() + float(payload.get("expires_in") or 900)
    with _credentials_lock:
        if (
            expected_generation is not None
            and expected_generation != _authorization_generation
        ) or (
            expected_refresh_token is not None
            and str(_cfg(_K_REFRESH, "")).strip() != expected_refresh_token
        ):
            raise ValueError(
                "kimi_code: credentials changed while authorizing or refreshing; "
                "please sign in again if needed."
            )
        _set(_K_REGION, region)
        _set(_K_ACCESS, access)
        if payload.get("refresh_token"):
            _set(_K_REFRESH, payload["refresh_token"])
        _set(_K_EXPIRES_AT, expires_at)
        if expected_refresh_token is None:
            _authorization_generation += 1
        # 保存不等待视频任务的配置锁，队列中的凭据仍可立即读取。
        config.try_save_config()


def clear_credentials() -> None:
    global _authorization_generation
    with _credentials_lock:
        _authorization_generation += 1
        for key in (_K_ACCESS, _K_REFRESH, _K_EXPIRES_AT, _K_USER_CODE):
            _set(key, "")
        config.try_save_config()


def is_authorized() -> bool:
    with _credentials_lock:
        return bool(
            str(_cfg(_K_REFRESH, "")).strip() or str(_cfg(_K_ACCESS, "")).strip()
        )


def authorized_region() -> str:
    with _credentials_lock:
        return str(_cfg(_K_REGION, "") or "")


def get_valid_credentials(*, deadline: float | None = None) -> tuple[str, str]:
    """一起返回有效 token 和签发区域，避免换号时混用两份凭证状态。"""
    with _credentials_lock:
        access = str(_cfg(_K_ACCESS, "")).strip()
        expires_at = float(_cfg(_K_EXPIRES_AT, 0) or 0)
        if access and time.time() < expires_at - _EXPIRY_MARGIN_SECONDS:
            return access, str(_cfg(_K_REGION, "") or "")
    if deadline is None:
        _refresh_lock.acquire()
    else:
        remaining = deadline - time.monotonic()
        if remaining <= 0 or not _refresh_lock.acquire(timeout=remaining):
            raise TimeoutError("kimi_code: token refresh budget exhausted")
    try:
        # 排队期间可能已有请求续期，因此重新读取完整凭据状态。
        with _credentials_lock:
            access = str(_cfg(_K_ACCESS, "")).strip()
            expires_at = float(_cfg(_K_EXPIRES_AT, 0) or 0)
            if access and time.time() < expires_at - _EXPIRY_MARGIN_SECONDS:
                return access, str(_cfg(_K_REGION, "") or "")
            refresh = str(_cfg(_K_REFRESH, "")).strip()
            if not refresh:
                raise ValueError(
                    "kimi_code: not authorized yet, please complete the Kimi "
                    "sign-in in Settings first."
                )
            region = str(_cfg(_K_REGION, "") or "china")
            generation = _authorization_generation
        logger.info("kimi_code: refreshing access token")
        if deadline is None:
            payload = _refresh(region, refresh)
        else:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError("kimi_code: token refresh budget exhausted")
            payload = _refresh(region, refresh, timeout=min(30, remaining))
        store_token_bundle(
            region,
            payload,
            expected_generation=generation,
            expected_refresh_token=refresh,
        )
        return payload["access_token"], region
    finally:
        _refresh_lock.release()


def coerce_timeout(value) -> float:
    if value in (None, ""):
        return DEFAULT_TIMEOUT_SECONDS
    try:
        parsed = float(value)
    except (TypeError, ValueError):
        raise ValueError(f"timeout must be a number, got '{value}'") from None
    if not math.isfinite(parsed) or parsed <= 0:
        raise ValueError(f"timeout must be a positive finite number, got '{value}'")
    return parsed
