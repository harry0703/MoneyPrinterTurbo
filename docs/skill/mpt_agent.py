#!/usr/bin/env python3
"""Cross-platform installation and video generation for the MoneyPrinterTurbo Skill."""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import tomllib
import urllib.error
import urllib.request
import uuid
import zipfile
from datetime import datetime, timezone
from pathlib import Path


PROJECT_ARCHIVE_URL = (
    "https://github.com/harry0703/MoneyPrinterTurbo/archive/refs/heads/main.zip"
)
DEFAULT_ROOT = Path.home() / "MoneyPrinterTurbo"
DEFAULT_VOICE_NAME = "zh-CN-XiaoxiaoNeural-Female"
DEFAULT_UV_LOCK_TIMEOUT = "1200"
NEEDS_INPUT_EXIT_CODE = 10
SUPPORTED_SOURCES = {
    "pexels",
    "pixabay",
    "coverr",
    "aigei",
    "pixelrouter",
    "martllm",
    "wavespeed",
    "volcengine_seedance",
    "ofox",
    "metaso_minimax",
    "muapi",
    "useapi",
    "infistar",
    "modelflare",
    "hiapi",
    "hotapi",
    "jalapeno",
    "yir",
    "imagineart",
    "loopling",
    "studiorouter",
    "beatapi",
    "lxmone",
    # Keep aligned with ``CLI_VIDEO_SOURCES`` in app.providers.material.registry. A source that
    # the CLI accepts must not be rejected here as unsupported.
    "openai_image",
    "codex_image",
    "useapi_image",
    "clipcloud_image",
    "local",
}
VOLCENGINE_ARK_API_KEY_URL = (
    "https://console.volcengine.com/ark/region:ark+cn-beijing/apikey"
)
OFOX_API_KEY_URL = "https://ofox.ai"
MUAPI_API_KEY_URL = "https://muapi.ai"
USEAPI_TOKEN_URL = (
    "https://useapi.net/docs/start-here/setup-useapi"
    "?utm_source=moneyprinterturbo&utm_medium=referral"
    "&utm_campaign=mpt-integration"
)
# useapi.net voice-over (Kling TTS, Google Vids, MiniMax and Mureka voices) and
# background music read the same token as the useapi.net video source.
USEAPI_VOICE_PREFIXES = ("useapi-kling:", "useapi-vids:", "useapi-minimax:", "useapi-mureka:")
USEAPI_BGM_TYPES = {"useapi"}
# Kling text-to-speech and ACE-Step v1.5 XL spend no credits on any plan.
USEAPI_FREE_VOICE_PREFIXES = ("useapi-kling:",)
USEAPI_FREE_MUSIC_MODELS = {"acemusic:ace-step-1.5-xl"}
CLIPCLOUD_API_KEY_URL = "https://clipcloud.cliplabs.top/panel/"
INFISTAR_VIDEO_API_KEY_URL = "https://infistar.cc/keys"
MODELFLARE_VIDEO_API_KEY_URL = "https://modelflare.dev/sign-up?utm_source=github&utm_campaign=moneyprinterturbo"
HIAPI_DOCS_URL = "https://hiapi.ai/en/docs"
HOTAPI_DOCS_URL = "https://hotapi.ai/en/docs/getting-started"
YIR_API_KEY_URL = "https://yir.ai/console/api-keys"
IMAGINEART_API_KEY_URL = "https://platform.imagine.art"
LOOPLING_API_KEY_URL = "https://loopling.ai/developers/keys"
STUDIOROUTER_API_KEY_URL = "https://studiorouter.com/dashboard#keys"
BEATAPI_API_KEY_URL = "https://beatapi.io/dashboard/apikeys"
LXMONE_API_KEY_URL = "https://lxmone.xyz/docs/"
JALAPENO_API_KEY_URL = "https://www.jalapeno-cloud.ai/MoneyPrinterTurbo"
PEXELS_API_KEY_URL = "https://www.pexels.com/api/"
PEXELS_VALIDATION_URL = "https://api.pexels.com/v1/collections?per_page=1"
PEXELS_API_KEY_HELP_URL = (
    "https://help.pexels.com/hc/en-us/articles/"
    "900004904026-How-do-I-get-an-API-key"
)

# Keep the recommended list focused on commonly used providers. When an LLM
# key is missing, the helper emits all choices at once to avoid extra turns.
RECOMMENDED_LLM_PROVIDERS = {
    "moonshot": (
        "Kimi / Moonshot AI",
        "https://platform.kimi.com?track_id=track-6eec1e56a4494e52adcaebbcbbefce59&aff=moneyprinterturbo",
    ),
    "openai": ("OpenAI", "https://platform.openai.com/api-keys"),
    "gemini": ("Google Gemini", "https://aistudio.google.com/app/apikey"),
    "deepseek": ("DeepSeek", "https://platform.deepseek.com/api_keys"),
    "hiapi": ("HiAPI", HIAPI_DOCS_URL),
    "hotapi": ("HotAPI", HOTAPI_DOCS_URL),
    "volcengine": (
        "ByteDance VolcEngine Ark / Doubao",
        "https://www.volcengine.com/activity/ai618?utm_source=MoneyPrinterTurbo",
    ),
    "minimax": ("MiniMax", "https://platform.minimax.io/"),
    "mimo": (
        "Xiaomi MiMo",
        "https://platform.xiaomimimo.com/docs/zh-CN/quick-start/first-api-call",
    ),
}
# Providers that generate without an API key stored in config.toml: Ollama,
# Rapid-MLX and dory2-metal talk to a local server, LiteLLM resolves credentials through its own
# environment, ``claude_code`` consumes the Claude subscription through the locally
# logged-in ``claude`` CLI, and ``kimi_code`` consumes the Kimi Code plan
# through the OAuth credentials the WebUI sign-in stores in config.toml.
# ``openai_codex`` and ``openai_chatgpt`` use separate local credential files.
# Keep this set aligned with the ``requires_api_key=False`` entries of
# ``app/models/llm_provider.py``; asking the user for a key that the provider
# never reads leaves the Skill stuck.
KEYLESS_LLM_PROVIDERS = {
    "ollama", "rapid_mlx", "dory2_metal", "litellm", "claude_code", "kimi_code",
    "openai_codex", "openai_chatgpt",
}
CUSTOM_OPENAI_PROVIDER = "oneapi"

# Hidden providers such as Qwen, Azure, and Grok remain usable when already
# selected, but are not automatic fallback candidates. A fully configured
# generic OpenAI-compatible endpoint can be reused safely.
ADDITIONAL_REUSABLE_PROVIDERS = (CUSTOM_OPENAI_PROVIDER,)


class SkillError(RuntimeError):
    """An actionable Skill error that can be reported without a traceback."""


def log(message: str) -> None:
    """Flush concise progress so the agent knows the long-running job started."""
    print(f"[MoneyPrinterTurbo] {message}", flush=True)


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Install MoneyPrinterTurbo and generate a final video from a topic."
    )
    parser.add_argument("--subject", required=True, help="video topic")
    parser.add_argument(
        "--root",
        type=Path,
        default=DEFAULT_ROOT,
        help=f"MoneyPrinterTurbo installation directory (default: {DEFAULT_ROOT})",
    )
    parser.add_argument(
        "cli_args",
        nargs=argparse.REMAINDER,
        help="additional MoneyPrinterTurbo CLI arguments placed after --",
    )
    args = parser.parse_args(argv)
    args.subject = args.subject.strip()
    if not args.subject:
        parser.error("--subject cannot be empty")
    if args.cli_args and args.cli_args[0] == "--":
        args.cli_args = args.cli_args[1:]
    return args


def _safe_extract(archive: zipfile.ZipFile, destination: Path) -> None:
    """Reject ZIP entries that would escape the temporary extraction directory."""
    destination = destination.resolve()
    for member in archive.infolist():
        target = (destination / member.filename).resolve()
        if target != destination and destination not in target.parents:
            raise SkillError(f"project archive contains an unsafe path: {member.filename}")
    archive.extractall(destination)


def ensure_project(root: Path) -> None:
    """Reuse an existing project or install it from the official GitHub archive."""
    root = root.expanduser().resolve()
    if (root / "cli.py").is_file() and (root / "config.example.toml").is_file():
        log(f"using existing project: {root}")
        return
    if root.exists() and any(root.iterdir()):
        raise SkillError(f"installation directory exists but is not a valid project: {root}")

    root.parent.mkdir(parents=True, exist_ok=True)
    log(f"first-time installation: downloading the official project to {root}")
    with tempfile.TemporaryDirectory(prefix="mpt-install-") as temp_dir_value:
        temp_dir = Path(temp_dir_value)
        archive_path = temp_dir / "MoneyPrinterTurbo.zip"
        request = urllib.request.Request(
            PROJECT_ARCHIVE_URL,
            headers={"User-Agent": "MoneyPrinterTurbo-Agent-Skill"},
        )
        with urllib.request.urlopen(request, timeout=120) as response:
            # Stream the archive to avoid holding a second full copy in memory.
            with archive_path.open("wb") as archive_file:
                shutil.copyfileobj(response, archive_file)
        with zipfile.ZipFile(archive_path) as archive:
            _safe_extract(archive, temp_dir)

        candidates = [
            path
            for path in temp_dir.iterdir()
            if path.is_dir() and (path / "cli.py").is_file()
        ]
        if len(candidates) != 1:
            raise SkillError("download completed but no valid MoneyPrinterTurbo project was found")
        if root.exists():
            root.rmdir()
        shutil.move(str(candidates[0]), str(root))
    log("project download completed")


def runtime_root(root: Path) -> Path:
    """Match the CLI's MPT_HOME resolution from its project working directory."""
    override = os.environ.get("MPT_HOME", "").strip()
    if not override:
        return root
    target = Path(override).expanduser()
    return (target if target.is_absolute() else root / target).resolve()


def ensure_config(root: Path) -> Path:
    """Create the initial configuration without overwriting an existing file."""
    config_path = runtime_root(root) / "config.toml"
    if not config_path.exists():
        config_path.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(root / "config.example.toml", config_path)
        log(f"created configuration file: {config_path}")
    return config_path


def _plain_config_value(text: str, key: str) -> str:
    """Read app settings with the same TOML syntax as the backend loader."""
    try:
        document = tomllib.loads(text)
    except tomllib.TOMLDecodeError as exc:
        # Configuration can contain credentials; do not echo its source text.
        raise SkillError("configuration is not valid TOML") from exc
    settings = document.get("app", document)
    if not isinstance(settings, dict):
        raise SkillError("configuration app settings must be a TOML table")
    value = settings.get(key, "")
    # Existing readiness/list consumers expect an unquoted string or JSON array.
    if isinstance(value, str):
        return value
    return json.dumps(value, ensure_ascii=False)


def _config_settings_span(text: str) -> tuple[int, int]:
    """Locate the app table (or legacy root settings), excluding other tables."""
    document = tomllib.loads(text)
    use_app = "app" in document
    start = None if use_app else 0
    for header in re.finditer(r"(?m)^\s*(\[[^\r\n]+\])[^\r\n]*$", text):
        try:
            table = tomllib.loads(header.group(0))
            # A table-looking line inside a multiline value is not a header.
            tomllib.loads(text[:header.end()])
        except tomllib.TOMLDecodeError:
            continue
        if start is not None:
            return start, header.start()
        if table == {"app": {}}:
            start = header.end()
    if start is None:
        raise SkillError("configuration app settings must use a TOML table")
    return start, len(text)


def _replace_config_value(text: str, key: str, value: object) -> str:
    """Replace one active field while preserving the configuration layout."""
    escaped_key = re.escape(key)
    key_pattern = rf"""(?:{escaped_key}|"{escaped_key}"|'{escaped_key}')"""
    pattern = re.compile(rf"(?m)^([ \t]*{key_pattern}\s*=\s*).*$")
    start, end = _config_settings_span(text)
    match = None
    for candidate in pattern.finditer(text, start, end):
        try:
            tomllib.loads(text[:candidate.start()])
        except tomllib.TOMLDecodeError:
            # Key-looking lines inside multiline strings are value content.
            continue
        match = candidate
        break
    if match is None:
        raise SkillError(f"configuration field not found in config.toml: {key}")
    value_start = match.start() + len(match.group(1))
    value_end = match.end()
    while True:
        try:
            tomllib.loads("replacement = " + text[value_start:value_end])
            break
        except tomllib.TOMLDecodeError as exc:
            next_line = text.find("\n", value_end + 1)
            if value_end == len(text):
                raise SkillError("configuration field is not valid TOML") from exc
            value_end = len(text) if next_line < 0 else next_line
    encoded = json.dumps(value, ensure_ascii=False)
    return text[:value_start] + encoded + text[value_end:]


def _has_configured_value(value: str) -> bool:
    """Treat empty strings and whitespace-only key arrays as unconfigured."""
    if not value:
        return False
    try:
        parsed = json.loads(value)
    except json.JSONDecodeError:
        return bool(value.strip())
    if isinstance(parsed, list):
        return any(str(item).strip() for item in parsed)
    return bool(str(parsed).strip())


def _parse_string_list(value: str) -> list[str]:
    """Parse a configured string list while removing blanks and duplicates."""
    try:
        parsed = json.loads(value)
    except json.JSONDecodeError:
        return []
    if not isinstance(parsed, list):
        return []
    return list(dict.fromkeys(str(item).strip() for item in parsed if str(item).strip()))


def apply_environment_config(config_path: Path) -> None:
    """Write supplied credentials while logging field names only."""
    provider = os.environ.get("MPT_LLM_PROVIDER", "").strip().lower()
    if provider == "openai_compatible":
        provider = CUSTOM_OPENAI_PROVIDER
    llm_key = os.environ.get("MPT_LLM_API_KEY", "").strip()
    base_url = os.environ.get("MPT_LLM_BASE_URL", "").strip()
    model_name = os.environ.get("MPT_LLM_MODEL_NAME", "").strip()
    pexels_key = os.environ.get("MPT_PEXELS_API_KEY", "").strip()
    seedance_key = os.environ.get("MPT_VOLCENGINE_ARK_API_KEY", "").strip()
    ofox_key = os.environ.get("MPT_OFOX_API_KEY", "").strip()
    metaso_minimax_key = os.environ.get(
        "MPT_METASO_MINIMAX_API_KEY", ""
    ).strip()
    muapi_key = os.environ.get("MPT_MUAPI_API_KEY", "").strip()
    useapi_token = os.environ.get("MPT_USEAPI_TOKEN", "").strip()
    clipcloud_key = os.environ.get("MPT_CLIPCLOUD_API_KEY", "").strip()
    infistar_video_key = os.environ.get("MPT_INFISTAR_VIDEO_API_KEY", "").strip()
    modelflare_video_key = os.environ.get("MPT_MODELFLARE_VIDEO_API_KEY", "").strip()
    hiapi_video_key = os.environ.get("MPT_HIAPI_VIDEO_API_KEY", "").strip()
    hotapi_video_key = os.environ.get("MPT_HOTAPI_VIDEO_API_KEY", "").strip()
    jalapeno_video_key = os.environ.get("MPT_JALAPENO_VIDEO_API_KEY", "").strip()
    yir_key = os.environ.get("MPT_YIR_API_KEY", "").strip()
    imagineart_key = os.environ.get("MPT_IMAGINEART_API_KEY", "").strip()
    loopling_key = os.environ.get("MPT_LOOPLING_API_KEY", "").strip()
    studiorouter_key = os.environ.get("MPT_STUDIOROUTER_API_KEY", "").strip()
    beatapi_video_key = os.environ.get("MPT_BEATAPI_VIDEO_API_KEY", "").strip()
    lxmone_key = os.environ.get("MPT_LXMONE_API_KEY", "").strip()
    if not any(
        (
            provider,
            llm_key,
            base_url,
            model_name,
            pexels_key,
            seedance_key,
            ofox_key,
            metaso_minimax_key,
            muapi_key,
            useapi_token,
            clipcloud_key,
            infistar_video_key,
            modelflare_video_key,
            hiapi_video_key,
            hotapi_video_key,
            jalapeno_video_key,
            yir_key,
            imagineart_key,
            loopling_key,
            studiorouter_key,
            beatapi_video_key,
            lxmone_key,
        )
    ):
        return

    text = config_path.read_text(encoding="utf-8")
    current_provider = (_plain_config_value(text, "llm_provider") or "moonshot").lower()
    provider = provider or current_provider
    changes: list[str] = []
    if os.environ.get("MPT_LLM_PROVIDER", "").strip():
        text = _replace_config_value(text, "llm_provider", provider)
        changes.append("llm_provider")
    if llm_key:
        text = _replace_config_value(text, f"{provider}_api_key", llm_key)
        changes.append(f"{provider}_api_key")
    if base_url:
        text = _replace_config_value(text, f"{provider}_base_url", base_url)
        changes.append(f"{provider}_base_url")
    if model_name:
        text = _replace_config_value(text, f"{provider}_model_name", model_name)
        changes.append(f"{provider}_model_name")
    if pexels_key:
        text = _replace_config_value(text, "pexels_api_keys", [pexels_key])
        changes.append("pexels_api_keys")
    if seedance_key:
        text = _replace_config_value(
            text, "volcengine_seedance_api_key", seedance_key
        )
        changes.append("volcengine_seedance_api_key")
    if ofox_key:
        text = _replace_config_value(text, "ofox_api_key", ofox_key)
        changes.append("ofox_api_key")
    if metaso_minimax_key:
        text = _replace_config_value(
            text, "metaso_minimax_api_key", metaso_minimax_key
        )
        changes.append("metaso_minimax_api_key")
    if muapi_key:
        text = _replace_config_value(text, "muapi_api_key", muapi_key)
        changes.append("muapi_api_key")
    if useapi_token:
        text = _replace_config_value(text, "useapi_api_token", useapi_token)
        changes.append("useapi_api_token")
    if clipcloud_key:
        text = _replace_config_value(text, "clipcloud_api_key", clipcloud_key)
        changes.append("clipcloud_api_key")
    if infistar_video_key:
        text = _replace_config_value(text, "infistar_video_api_key", infistar_video_key)
        changes.append("infistar_video_api_key")
    if modelflare_video_key:
        text = _replace_config_value(text, "modelflare_video_api_key", modelflare_video_key)
        changes.append("modelflare_video_api_key")
    if hiapi_video_key:
        text = _replace_config_value(text, "hiapi_video_api_key", hiapi_video_key)
        changes.append("hiapi_video_api_key")
    if hotapi_video_key:
        text = _replace_config_value(text, "hotapi_video_api_key", hotapi_video_key)
        changes.append("hotapi_video_api_key")
    if jalapeno_video_key:
        text = _replace_config_value(text, "jalapeno_video_api_key", jalapeno_video_key)
        changes.append("jalapeno_video_api_key")
    if yir_key:
        text = _replace_config_value(text, "yir_api_key", yir_key)
        changes.append("yir_api_key")
    if imagineart_key:
        text = _replace_config_value(text, "imagineart_api_key", imagineart_key)
        changes.append("imagineart_api_key")
    if loopling_key:
        text = _replace_config_value(text, "loopling_api_key", loopling_key)
        changes.append("loopling_api_key")
    if studiorouter_key:
        text = _replace_config_value(text, "studiorouter_api_key", studiorouter_key)
        changes.append("studiorouter_api_key")
    if beatapi_video_key:
        text = _replace_config_value(text, "beatapi_video_api_key", beatapi_video_key)
        changes.append("beatapi_video_api_key")
    if lxmone_key:
        text = _replace_config_value(text, "lxmone_api_key", lxmone_key)
        changes.append("lxmone_api_key")
    config_path.write_text(text, encoding="utf-8")
    log("updated configuration fields: " + ", ".join(changes))


def _provider_is_ready(text: str, provider: str) -> bool:
    """Return whether a provider has enough configuration to generate."""
    if provider == "kimi_code":
        # 不需要 API Key，但需要 WebUI「使用 Kimi 登录」后写入的 OAuth 凭证；
        # 没有凭证时不能当作就绪，否则生成会在运行时才报未授权。
        return any(
            _has_configured_value(_plain_config_value(text, field))
            for field in ("kimi_code_refresh_token", "kimi_code_access_token")
        )
    if provider in KEYLESS_LLM_PROVIDERS:
        return True
    if not _has_configured_value(
        _plain_config_value(text, f"{provider}_api_key")
    ):
        return False
    if provider == CUSTOM_OPENAI_PROVIDER:
        return all(
            _has_configured_value(_plain_config_value(text, f"{provider}_{suffix}"))
            for suffix in ("base_url", "model_name")
        )
    return True


def reuse_existing_llm_provider(config_path: Path) -> str:
    """
    Reuse existing LLM credentials before asking the user for another key.

    Keep the current provider when it is ready. Otherwise, scan configured
    recommended providers in UI order and update ``llm_provider``. Credential
    values are inspected in memory and are never logged.
    """
    text = config_path.read_text(encoding="utf-8")
    current_provider = (_plain_config_value(text, "llm_provider") or "moonshot").lower()
    if _provider_is_ready(text, current_provider):
        return current_provider

    reusable_providers = (
        *RECOMMENDED_LLM_PROVIDERS,
        *ADDITIONAL_REUSABLE_PROVIDERS,
    )
    for provider in reusable_providers:
        if _provider_is_ready(text, provider):
            text = _replace_config_value(text, "llm_provider", provider)
            config_path.write_text(text, encoding="utf-8")
            log(f"reusing configured LLM provider: {provider}")
            return provider
    return current_provider


def selected_video_source(cli_args: list[str]) -> str:
    """Read the effective material source from forwarded CLI arguments."""
    source = "pexels"
    for index, item in enumerate(cli_args):
        if item == "--video-source" and index + 1 < len(cli_args):
            source = cli_args[index + 1].strip().lower()
        if item.startswith("--video-source="):
            source = item.split("=", 1)[1].strip().lower()
    return source


def has_cli_option(cli_args: list[str], option: str) -> bool:
    """Return whether forwarded arguments explicitly set a CLI option."""
    return any(item == option or item.startswith(f"{option}=") for item in cli_args)


def _last_cli_value(cli_args: list[str], option: str) -> str:
    value = ""
    for index, item in enumerate(cli_args):
        if item == option and index + 1 < len(cli_args):
            value = cli_args[index + 1]
        elif item.startswith(f"{option}="):
            value = item.split("=", 1)[1]
    return value.strip()


def _requires_llm(cli_args: list[str]) -> bool:
    # Match task.generate_script and the local-material terms bypass.
    return not _last_cli_value(cli_args, "--video-script") or (
        selected_video_source(cli_args) != "local"
        and not _last_cli_value(cli_args, "--video-terms")
    )


def _uses_useapi_audio(cli_args: list[str]) -> bool:
    """Whether the run reads its voice-over or background music via useapi.net."""
    voice_name = _last_cli_value(cli_args, "--voice-name").lower()
    bgm_type = _last_cli_value(cli_args, "--bgm-type").lower()
    return voice_name.startswith(USEAPI_VOICE_PREFIXES) or bgm_type in USEAPI_BGM_TYPES


def _spends_useapi_audio_credits(text: str, cli_args: list[str]) -> bool:
    """Match the confirmation cli.py requires for paid useapi.net audio."""
    stop_at = _last_cli_value(cli_args, "--stop-at") or "video"
    if stop_at in {"script", "terms"}:
        return False
    voice_name = _last_cli_value(cli_args, "--voice-name").lower()
    if (
        voice_name.startswith(USEAPI_VOICE_PREFIXES)
        and not voice_name.startswith(USEAPI_FREE_VOICE_PREFIXES)
        and not _last_cli_value(cli_args, "--custom-audio-file")
    ):
        return True
    if (
        stop_at != "video"
        or _last_cli_value(cli_args, "--bgm-type").lower() not in USEAPI_BGM_TYPES
    ):
        return False
    try:
        if float(_last_cli_value(cli_args, "--bgm-volume") or 1) <= 0:
            return False  # A silent track is never generated.
    except ValueError:
        pass  # cli.py reports the invalid volume.
    model = _plain_config_value(text, "useapi_music_model").strip()
    return model not in USEAPI_FREE_MUSIC_MODELS


def missing_config(config_path: Path, cli_args: list[str]) -> tuple[str, list[str]]:
    """Return the active provider and only the fields required by this run."""
    text = config_path.read_text(encoding="utf-8")
    provider = (_plain_config_value(text, "llm_provider") or "moonshot").lower()
    missing: list[str] = []
    needs_llm = _requires_llm(cli_args)
    if needs_llm and provider not in KEYLESS_LLM_PROVIDERS and not _has_configured_value(
        _plain_config_value(text, f"{provider}_api_key")
    ):
        missing.append(f"{provider}_api_key")
    if needs_llm and provider == "kimi_code" and not _provider_is_ready(text, provider):
        # 无 Key 可填，缺失的是 WebUI 登录动作而不是配置字段。
        missing.append("kimi_code_sign_in")
    if needs_llm and provider == CUSTOM_OPENAI_PROVIDER:
        for suffix in ("base_url", "model_name"):
            field = f"{provider}_{suffix}"
            if not _has_configured_value(_plain_config_value(text, field)):
                missing.append(field)

    source = selected_video_source(cli_args)
    if source not in SUPPORTED_SOURCES:
        raise SkillError(f"unsupported video source: {source}")
    if source == "local" and not has_cli_option(cli_args, "--video-materials"):
        raise SkillError(
            "Local video source requires --video-materials pointing to a "
            "directory of video files"
        )
    if source == "volcengine_seedance":
        # 与运行时 Provider 保持完全一致的凭据优先级，避免 Skill 预检通过后
        # 主程序却读取了另一把 Key。ARK_API_KEY 语义过于宽泛，明确不再兼容。
        value = (
            _plain_config_value(text, "volcengine_seedance_api_key").strip()
            or os.environ.get("VOLCENGINE_ARK_API_KEY", "").strip()
            or _plain_config_value(text, "volcengine_api_key").strip()
        )
        if not _has_configured_value(value):
            missing.append("volcengine_seedance_api_key")
        if not has_cli_option(cli_args, "--confirm-seedance-charge"):
            missing.append("confirm_seedance_charge")
    elif source == "aigei":
        if not _has_configured_value(_plain_config_value(text, "aigei_api_key")):
            missing.append("aigei_api_key")
        if not has_cli_option(cli_args, "--confirm-aigei-charge"):
            missing.append("confirm_aigei_charge")
    elif source == "pixelrouter":
        value = (
            _plain_config_value(text, "pixelrouter_api_key").strip()
            or os.environ.get("PIXELROUTER_API_KEY", "").strip()
        )
        if not _has_configured_value(value):
            missing.append("pixelrouter_api_key")
        if not has_cli_option(cli_args, "--confirm-pixelrouter-charge"):
            missing.append("confirm_pixelrouter_charge")
    elif source == "martllm":
        value = (
            _plain_config_value(text, "martllm_api_key").strip()
            or os.environ.get("MARTLLM_API_KEY", "").strip()
        )
        if not _has_configured_value(value):
            missing.append("martllm_api_key")
        if not has_cli_option(cli_args, "--confirm-martllm-charge"):
            missing.append("confirm_martllm_charge")
    elif source == "wavespeed":
        # WaveSpeed 的运行时凭据只来自 wavespeed_api_keys，没有环境变量回退，
        # 这里保持同一口径。按次计费的生成源还必须显式确认收费。
        if not _has_configured_value(
            _plain_config_value(text, "wavespeed_api_keys")
        ):
            missing.append("wavespeed_api_keys")
        if not has_cli_option(cli_args, "--confirm-wavespeed-charge"):
            missing.append("confirm_wavespeed_charge")
    elif source == "ofox":
        # 与运行时 Provider 保持完全一致的凭据优先级：配置键优先，其次是
        # 语义明确的 OFOX_API_KEY 环境变量。
        value = (
            _plain_config_value(text, "ofox_api_key").strip()
            or os.environ.get("OFOX_API_KEY", "").strip()
        )
        if not _has_configured_value(value):
            missing.append("ofox_api_key")
        if not has_cli_option(cli_args, "--confirm-ofox-charge"):
            missing.append("confirm_ofox_charge")
    elif source == "metaso_minimax":
        # 秘塔 Key 与 MiniMax 官方 LLM Key 不互通，Skill 必须沿用运行时的
        # 独立配置优先级，不能因为已经配置 minimax_api_key 就误判为可用。
        value = (
            _plain_config_value(text, "metaso_minimax_api_key").strip()
            or os.environ.get("METASO_MINIMAX_API_KEY", "").strip()
        )
        if not _has_configured_value(value):
            missing.append("metaso_minimax_api_key")
        if not has_cli_option(cli_args, "--confirm-metaso-minimax-charge"):
            missing.append("confirm_metaso_minimax_charge")
    elif source == "muapi":
        value = (
            _plain_config_value(text, "muapi_api_key").strip()
            or os.environ.get("MUAPI_API_KEY", "").strip()
        )
        if not _has_configured_value(value):
            missing.append("muapi_api_key")
        if not has_cli_option(cli_args, "--confirm-muapi-charge"):
            missing.append("confirm_muapi_charge")
    elif source in {"useapi", "useapi_image"}:
        # Same order as useapi.get_api_key: the config key, then USEAPI_TOKEN.
        # Video and image sources share one token.
        value = (
            _plain_config_value(text, "useapi_api_token").strip()
            or os.environ.get("USEAPI_TOKEN", "").strip()
        )
        if not _has_configured_value(value):
            missing.append("useapi_api_token")
        # Videos and Kling images spend credits on the user's own account;
        # Nano Banana images do not, so they need no charge confirmation.
        spends_credits = source == "useapi" or _plain_config_value(
            text, "useapi_image_model"
        ).strip().startswith("kling-")
        if spends_credits and not has_cli_option(
            cli_args, "--confirm-useapi-charge"
        ):
            missing.append("confirm_useapi_charge")
    elif source == "clipcloud_image":
        # Same order as clipcloud.get_api_key: the config key, then CLIPCLOUD_API_KEY.
        value = (
            _plain_config_value(text, "clipcloud_api_key").strip()
            or os.environ.get("CLIPCLOUD_API_KEY", "").strip()
        )
        if not _has_configured_value(value):
            missing.append("clipcloud_api_key")
        if not has_cli_option(cli_args, "--confirm-clipcloud-charge"):
            missing.append("confirm_clipcloud_charge")
    elif source == "infistar":
        # 视频凭据独立于同品牌 LLM，预检必须与 infistar_video.get_api_key 一致。
        value = (
            _plain_config_value(text, "infistar_video_api_key").strip()
            or os.environ.get("INFISTAR_VIDEO_API_KEY", "").strip()
        )
        if not _has_configured_value(value):
            missing.append("infistar_video_api_key")
        if not has_cli_option(cli_args, "--confirm-infistar-charge"):
            missing.append("confirm_infistar_charge")
    elif source == "jalapeno":
        value = (
            _plain_config_value(text, "jalapeno_video_api_key").strip()
            or os.environ.get("JALAPENO_VIDEO_API_KEY", "").strip()
            or _plain_config_value(text, "jalapeno_api_key").strip()
        )
        # 同时缺少 LLM 和视频凭据时，只索取一次可共享的大模型 Key。
        if not _has_configured_value(value) and "jalapeno_api_key" not in missing:
            missing.append("jalapeno_video_api_key")
        if not has_cli_option(cli_args, "--confirm-jalapeno-charge"):
            missing.append("confirm_jalapeno_charge")
    elif source == "modelflare":
        value = (
            _plain_config_value(text, "modelflare_video_api_key").strip()
            or os.environ.get("MODELFLARE_VIDEO_API_KEY", "").strip()
            or _plain_config_value(text, "modelflare_api_key").strip()
        )
        if not _has_configured_value(value) and "modelflare_api_key" not in missing:
            missing.append("modelflare_video_api_key")
        if not has_cli_option(cli_args, "--confirm-modelflare-charge"):
            missing.append("confirm_modelflare_charge")
    elif source == "hiapi":
        value = (
            _plain_config_value(text, "hiapi_video_api_key").strip()
            or os.environ.get("HIAPI_VIDEO_API_KEY", "").strip()
            or _plain_config_value(text, "hiapi_api_key").strip()
        )
        if not _has_configured_value(value) and "hiapi_api_key" not in missing:
            missing.append("hiapi_video_api_key")
        if not has_cli_option(cli_args, "--confirm-hiapi-charge"):
            missing.append("confirm_hiapi_charge")
    elif source == "hotapi":
        value = (
            _plain_config_value(text, "hotapi_video_api_key").strip()
            or os.environ.get("HOTAPI_VIDEO_API_KEY", "").strip()
            or _plain_config_value(text, "hotapi_api_key").strip()
        )
        if not _has_configured_value(value) and "hotapi_api_key" not in missing:
            missing.append("hotapi_video_api_key")
        if not has_cli_option(cli_args, "--confirm-hotapi-charge"):
            missing.append("confirm_hotapi_charge")
    elif source == "yir":
        value = (
            _plain_config_value(text, "yir_api_key").strip()
            or os.environ.get("YIR_API_KEY", "").strip()
        )
        if not _has_configured_value(value):
            missing.append("yir_api_key")
        if not has_cli_option(cli_args, "--confirm-yir-charge"):
            missing.append("confirm_yir_charge")
    elif source == "imagineart":
        value = (
            _plain_config_value(text, "imagineart_api_key").strip()
            or os.environ.get("IMAGINE_API_KEY", "").strip()
        )
        if not _has_configured_value(value):
            missing.append("imagineart_api_key")
        if not has_cli_option(cli_args, "--confirm-imagineart-charge"):
            missing.append("confirm_imagineart_charge")
    elif source == "loopling":
        value = (
            _plain_config_value(text, "loopling_api_key").strip()
            or os.environ.get("LOOPLING_API_KEY", "").strip()
        )
        if not _has_configured_value(value):
            missing.append("loopling_api_key")
        if not has_cli_option(cli_args, "--confirm-loopling-charge"):
            missing.append("confirm_loopling_charge")
    elif source == "beatapi":
        value = (
            _plain_config_value(text, "beatapi_video_api_key").strip()
            or os.environ.get("BEATAPI_VIDEO_API_KEY", "").strip()
            or os.environ.get("BEATAPI_API_KEY", "").strip()
            or _plain_config_value(text, "beatapi_api_key").strip()
        )
        if not _has_configured_value(value) and "beatapi_api_key" not in missing:
            missing.append("beatapi_video_api_key")
        if not has_cli_option(cli_args, "--confirm-beatapi-charge"):
            missing.append("confirm_beatapi_charge")
    elif source == "studiorouter":
        value = (
            _plain_config_value(text, "studiorouter_api_key").strip()
            or os.environ.get("STUDIOROUTER_API_KEY", "").strip()
        )
        if not _has_configured_value(value):
            missing.append("studiorouter_api_key")
        if not has_cli_option(cli_args, "--confirm-studiorouter-charge"):
            missing.append("confirm_studiorouter_charge")
    elif source == "lxmone":
        value = (
            _plain_config_value(text, "lxmone_api_key").strip()
            or os.environ.get("LXMONE_API_KEY", "").strip()
        )
        if not _has_configured_value(value):
            missing.append("lxmone_api_key")
        if not has_cli_option(cli_args, "--confirm-lxmone-charge"):
            missing.append("confirm_lxmone_charge")
    elif source == "codex_image":
        if not _has_configured_value(_plain_config_value(text, "codex_image_model_name")):
            missing.append("codex_image_model_name")
        # This bootstrap helper runs without application dependencies. Presence
        # is only a hint; the runtime validates/decrypts the shared session.
        connected = (config_path.parent / "storage" / "auth" / "openai_codex.bin").is_file()
        if not connected:
            missing.append("codex_sign_in")
    elif source == "openai_image":
        # 与运行时的 is_openai_image_enabled() 保持一致：文生图素材源只要求端点
        # 与模型名。完全本地的 ComfyUI/SD 网关允许不配置 API Key，因此这里不
        # 能把 openai_image_api_keys 当作必填项。
        for field in ("openai_image_base_url", "openai_image_model"):
            if not _has_configured_value(_plain_config_value(text, field)):
                missing.append(field)
    elif source != "local":
        value = _plain_config_value(text, f"{source}_api_keys")
        if not _has_configured_value(value):
            missing.append(f"{source}_api_keys")
    if _uses_useapi_audio(cli_args) and "useapi_api_token" not in missing:
        # Same order as useapi_audio.get_api_key: the config key, then USEAPI_TOKEN.
        value = (
            _plain_config_value(text, "useapi_api_token").strip()
            or os.environ.get("USEAPI_TOKEN", "").strip()
        )
        if not _has_configured_value(value):
            missing.append("useapi_api_token")
    if (
        "confirm_useapi_charge" not in missing
        and _spends_useapi_audio_credits(text, cli_args)
        and not has_cli_option(cli_args, "--confirm-useapi-charge")
    ):
        missing.append("confirm_useapi_charge")
    return provider, missing


def report_missing_config(provider: str, missing: list[str]) -> int:
    """Tell the agent exactly which credentials must be requested."""
    print("MPT_NEEDS_INPUT")
    print(f"LLM_PROVIDER={provider}")
    for field in missing:
        print(f"MISSING={field}")
    if any(
        field.endswith("_api_key")
        and field not in {
            "aigei_api_key",
            "volcengine_seedance_api_key",
            "ofox_api_key",
            "metaso_minimax_api_key",
            "muapi_api_key",
            "clipcloud_api_key",
            "infistar_video_api_key",
            "modelflare_video_api_key",
            "hiapi_video_api_key",
            "hotapi_video_api_key",
            "jalapeno_video_api_key",
            "yir_api_key",
            "imagineart_api_key",
            "loopling_api_key",
            "beatapi_video_api_key",
            "studiorouter_api_key",
            "lxmone_api_key",
        }
        for field in missing
    ):
        print("LLM_PROVIDER_OPTIONS_BEGIN")
        for provider_id, (label, url) in RECOMMENDED_LLM_PROVIDERS.items():
            print(f"LLM_PROVIDER_OPTION={provider_id}|{label}|{url}")
        print(
            "LLM_PROVIDER_OPTION=oneapi|Other OpenAI-compatible provider|"
            "requires an API key, API base URL, and model name"
        )
        print("LLM_PROVIDER_OPTIONS_END")
    if any(field.startswith(f"{CUSTOM_OPENAI_PROVIDER}_") for field in missing):
        print(
            "OPENAI_COMPATIBLE_REQUIRED="
            "API key, API base URL, model name"
        )
    if any(field.startswith("openai_image_") for field in missing):
        print(
            "OPENAI_IMAGE_REQUIRED="
            "openai_image_base_url, openai_image_model (the API key is optional "
            "for local gateways)"
        )
    if "codex_sign_in" in missing:
        print("CODEX_SIGN_IN_REQUIRED=Open Codex account settings in the WebUI and sign in once for text and images")
    if "pexels_api_keys" in missing:
        print(f"PEXELS_API_KEY_URL={PEXELS_API_KEY_URL}")
        print(f"PEXELS_API_KEY_HELP_URL={PEXELS_API_KEY_HELP_URL}")
    if "kimi_code_sign_in" in missing:
        print(
            "KIMI_CODE_SIGN_IN_REQUIRED="
            "open Settings -> LLM Settings and sign in with Kimi"
        )
    if "volcengine_seedance_api_key" in missing:
        print(f"VOLCENGINE_ARK_API_KEY_URL={VOLCENGINE_ARK_API_KEY_URL}")
        print("VOLCENGINE_ARK_API_KEY_ENV=MPT_VOLCENGINE_ARK_API_KEY")
    if "confirm_seedance_charge" in missing:
        print("SEEDANCE_CHARGE_CONFIRMATION_REQUIRED=--confirm-seedance-charge")
    if "pixelrouter_api_key" in missing:
        print("PIXELROUTER_API_KEY_ENV=PIXELROUTER_API_KEY")
    if "confirm_pixelrouter_charge" in missing:
        print("PIXELROUTER_CHARGE_CONFIRMATION_REQUIRED=--confirm-pixelrouter-charge")
    if "martllm_api_key" in missing:
        print("MARTLLM_API_KEY_ENV=MARTLLM_API_KEY")
    if "confirm_martllm_charge" in missing:
        print("MARTLLM_CHARGE_CONFIRMATION_REQUIRED=--confirm-martllm-charge")
    if "confirm_wavespeed_charge" in missing:
        print("WAVESPEED_CHARGE_CONFIRMATION_REQUIRED=--confirm-wavespeed-charge")
    if "aigei_api_key" in missing:
        print("AIGEI_API_KEY_URL=https://www.aigei.com/open/console/apikey")
    if "confirm_aigei_charge" in missing:
        print("AIGEI_CHARGE_CONFIRMATION_REQUIRED=--confirm-aigei-charge")
    if "ofox_api_key" in missing:
        print(f"OFOX_API_KEY_URL={OFOX_API_KEY_URL}")
        print("OFOX_API_KEY_ENV=MPT_OFOX_API_KEY")
    if "confirm_ofox_charge" in missing:
        print("OFOX_CHARGE_CONFIRMATION_REQUIRED=--confirm-ofox-charge")
    if "metaso_minimax_api_key" in missing:
        print("METASO_MINIMAX_API_KEY_ENV=MPT_METASO_MINIMAX_API_KEY")
    if "confirm_metaso_minimax_charge" in missing:
        print(
            "METASO_MINIMAX_CHARGE_CONFIRMATION_REQUIRED="
            "--confirm-metaso-minimax-charge"
        )
    if "muapi_api_key" in missing:
        print(f"MUAPI_API_KEY_URL={MUAPI_API_KEY_URL}")
        print("MUAPI_API_KEY_ENV=MPT_MUAPI_API_KEY")
    if "confirm_muapi_charge" in missing:
        print("MUAPI_CHARGE_CONFIRMATION_REQUIRED=--confirm-muapi-charge")
    if "useapi_api_token" in missing:
        print(f"USEAPI_TOKEN_URL={USEAPI_TOKEN_URL}")
        print("USEAPI_TOKEN_ENV=MPT_USEAPI_TOKEN")
    if "confirm_useapi_charge" in missing:
        print("USEAPI_CHARGE_CONFIRMATION_REQUIRED=--confirm-useapi-charge")
    if "clipcloud_api_key" in missing:
        print(f"CLIPCLOUD_API_KEY_URL={CLIPCLOUD_API_KEY_URL}")
        print("CLIPCLOUD_API_KEY_ENV=MPT_CLIPCLOUD_API_KEY")
    if "confirm_clipcloud_charge" in missing:
        print("CLIPCLOUD_CHARGE_CONFIRMATION_REQUIRED=--confirm-clipcloud-charge")
    if "infistar_video_api_key" in missing:
        print(f"INFISTAR_VIDEO_API_KEY_URL={INFISTAR_VIDEO_API_KEY_URL}")
        print("INFISTAR_VIDEO_API_KEY_ENV=MPT_INFISTAR_VIDEO_API_KEY")
    if "confirm_infistar_charge" in missing:
        print("INFISTAR_CHARGE_CONFIRMATION_REQUIRED=--confirm-infistar-charge")
    if "modelflare_video_api_key" in missing:
        print(f"MODELFLARE_VIDEO_API_KEY_URL={MODELFLARE_VIDEO_API_KEY_URL}")
        print("MODELFLARE_VIDEO_API_KEY_ENV=MPT_MODELFLARE_VIDEO_API_KEY")
    if "confirm_modelflare_charge" in missing:
        print("MODELFLARE_CHARGE_CONFIRMATION_REQUIRED=--confirm-modelflare-charge")
    if "hiapi_video_api_key" in missing:
        print(f"HIAPI_VIDEO_API_KEY_URL={HIAPI_DOCS_URL}")
        print("HIAPI_VIDEO_API_KEY_ENV=MPT_HIAPI_VIDEO_API_KEY")
    if "confirm_hiapi_charge" in missing:
        print("HIAPI_CHARGE_CONFIRMATION_REQUIRED=--confirm-hiapi-charge")
    if "hotapi_video_api_key" in missing:
        print(f"HOTAPI_VIDEO_API_KEY_URL={HOTAPI_DOCS_URL}")
        print("HOTAPI_VIDEO_API_KEY_ENV=MPT_HOTAPI_VIDEO_API_KEY")
    if "confirm_hotapi_charge" in missing:
        print("HOTAPI_CHARGE_CONFIRMATION_REQUIRED=--confirm-hotapi-charge")
    if "yir_api_key" in missing:
        print(f"YIR_API_KEY_URL={YIR_API_KEY_URL}")
        print("YIR_API_KEY_ENV=MPT_YIR_API_KEY")
    if "confirm_yir_charge" in missing:
        print("YIR_CHARGE_CONFIRMATION_REQUIRED=--confirm-yir-charge")
    if "imagineart_api_key" in missing:
        print(f"IMAGINEART_API_KEY_URL={IMAGINEART_API_KEY_URL}")
        print("IMAGINEART_API_KEY_ENV=MPT_IMAGINEART_API_KEY")
    if "confirm_imagineart_charge" in missing:
        print("IMAGINEART_CHARGE_CONFIRMATION_REQUIRED=--confirm-imagineart-charge")
    if "loopling_api_key" in missing:
        print(f"LOOPLING_API_KEY_URL={LOOPLING_API_KEY_URL}")
        print("LOOPLING_API_KEY_ENV=MPT_LOOPLING_API_KEY")
    if "confirm_loopling_charge" in missing:
        print("LOOPLING_CHARGE_CONFIRMATION_REQUIRED=--confirm-loopling-charge")
    if "beatapi_video_api_key" in missing:
        print(f"BEATAPI_VIDEO_API_KEY_URL={BEATAPI_API_KEY_URL}")
        print("BEATAPI_VIDEO_API_KEY_ENV=MPT_BEATAPI_VIDEO_API_KEY")
    if "confirm_beatapi_charge" in missing:
        print("BEATAPI_CHARGE_CONFIRMATION_REQUIRED=--confirm-beatapi-charge")
    if "studiorouter_api_key" in missing:
        print(f"STUDIOROUTER_API_KEY_URL={STUDIOROUTER_API_KEY_URL}")
        print("STUDIOROUTER_API_KEY_ENV=MPT_STUDIOROUTER_API_KEY")
    if "confirm_studiorouter_charge" in missing:
        print("STUDIOROUTER_CHARGE_CONFIRMATION_REQUIRED=--confirm-studiorouter-charge")
    if "lxmone_api_key" in missing:
        print(f"LXMONE_API_KEY_URL={LXMONE_API_KEY_URL}")
        print("LXMONE_API_KEY_ENV=MPT_LXMONE_API_KEY")
    if "confirm_lxmone_charge" in missing:
        print("LXMONE_CHARGE_CONFIRMATION_REQUIRED=--confirm-lxmone-charge")
    if "jalapeno_video_api_key" in missing or "jalapeno_api_key" in missing:
        print(f"JALAPENO_API_KEY_URL={JALAPENO_API_KEY_URL}")
    if "jalapeno_video_api_key" in missing:
        print("JALAPENO_VIDEO_API_KEY_ENV=MPT_JALAPENO_VIDEO_API_KEY")
    if "confirm_jalapeno_charge" in missing:
        print("JALAPENO_CHARGE_CONFIRMATION_REQUIRED=--confirm-jalapeno-charge")
    print("Request only the listed values, set the environment variables, and rerun the same command.")
    return NEEDS_INPUT_EXIT_CODE


def report_invalid_pexels_config() -> int:
    """Request only a new Pexels key when every configured key is rejected."""
    print("MPT_NEEDS_INPUT")
    print("INVALID=pexels_api_keys")
    print(f"PEXELS_API_KEY_URL={PEXELS_API_KEY_URL}")
    print(f"PEXELS_API_KEY_HELP_URL={PEXELS_API_KEY_HELP_URL}")
    print("All configured Pexels API keys were rejected or are unavailable. Provide a new key.")
    return NEEDS_INPUT_EXIT_CODE


def _validate_pexels_key(api_key: str) -> str:
    """
    Return ``valid``, ``rejected``, or ``unknown`` for a Pexels key.

    HTTP 401 and 403 responses reject credentials. Rate limits, network and
    server errors return unknown so temporary failures cannot remove a key.
    """
    # Curated and popular search requests may hit a public cache and return 200
    # without valid authorization. My Collections is account-specific, requires
    # authentication, and still returns 200 for an empty collection list.
    request = urllib.request.Request(
        PEXELS_VALIDATION_URL,
        headers={
            "Authorization": api_key,
            "User-Agent": "MoneyPrinterTurbo-Agent-Skill",
        },
    )
    try:
        with urllib.request.urlopen(request, timeout=15) as response:
            return "valid" if 200 <= response.status < 300 else "unknown"
    except urllib.error.HTTPError as exc:
        if exc.code in {401, 403}:
            return "rejected"
        return "unknown"
    except (TimeoutError, urllib.error.URLError):
        return "unknown"


def validate_pexels_config(config_path: Path, cli_args: list[str]) -> bool:
    """
    Validate all Pexels keys used by the default material source.

    Downstream code selects configured keys randomly. Keeping rejected keys can
    cause intermittent 401 responses and missing material results. If at least
    one key is verified, remove only explicitly rejected keys. If validation is impossible
    because of a transient network failure, keep the original configuration.
    """
    if selected_video_source(cli_args) != "pexels":
        return True

    text = config_path.read_text(encoding="utf-8")
    keys = _parse_string_list(_plain_config_value(text, "pexels_api_keys"))
    if not keys:
        return False

    valid_keys: list[str] = []
    retained_keys: list[str] = []
    rejected_count = 0
    unknown_count = 0
    for api_key in keys:
        status = _validate_pexels_key(api_key)
        if status == "valid":
            valid_keys.append(api_key)
            retained_keys.append(api_key)
        elif status == "rejected":
            rejected_count += 1
        else:
            unknown_count += 1
            retained_keys.append(api_key)

    if valid_keys:
        if retained_keys != keys:
            text = _replace_config_value(text, "pexels_api_keys", retained_keys)
            config_path.write_text(text, encoding="utf-8")
        log(
            "Pexels key validation completed: "
            f"valid={len(valid_keys)}, rejected={rejected_count}, "
            f"unknown={unknown_count}"
        )
        return True
    if unknown_count:
        log("Pexels keys could not be verified due to a network or service error; keeping the existing configuration")
        return True

    log(f"Pexels key validation failed: all {rejected_count} configured keys are unusable")
    return False


def result_manifest_path(root: Path) -> Path:
    return root / ".agent-logs" / "moneyprinterturbo-video" / "latest-result.json"


def write_result_manifest(root: Path, payload: dict[str, object]) -> Path:
    """
    Atomically write the stable result file for agents that cannot wait.

    The file contains task status and result paths only, never configuration
    contents, credentials, or full logs.
    """
    result_path = result_manifest_path(root)
    result_path.parent.mkdir(parents=True, exist_ok=True)
    data = {
        "updated_at": datetime.now(timezone.utc).isoformat(),
        **payload,
    }
    unique_suffix = str(uuid.uuid4()).replace("-", "")
    temp_path = result_path.with_name(
        f".{result_path.name}.{os.getpid()}.{unique_suffix}.tmp"
    )
    temp_path.write_text(
        json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    temp_path.replace(result_path)
    return result_path.resolve()


def run_checked(command: list[str], *, cwd: Path) -> None:
    """延长首次安装的缓存锁等待，失败时保留末尾日志和排查提示。"""
    log("installing or verifying project dependencies with uv")
    # 多个安装进程可能共享较大的 wheel 缓存；只给子进程设置默认值，
    # 保留用户覆盖及其他环境变量，不改变当前进程或视频生成子进程的环境。
    sync_env = os.environ.copy()
    sync_env.setdefault("UV_LOCK_TIMEOUT", DEFAULT_UV_LOCK_TIMEOUT)
    result = subprocess.run(
        command,
        cwd=cwd,
        env=sync_env,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    if result.returncode != 0:
        output_tail = (result.stdout or "").splitlines()[-30:]
        if output_tail:
            print("\n".join(output_tail), file=sys.stderr)
        output = (result.stdout or "").lower()
        if "lock" in output and ("timeout" in output or "timed out" in output):
            print(
                "uv timed out waiting for a cache lock. Wait for other uv installs "
                "to finish, then retry. If needed, increase UV_LOCK_TIMEOUT "
                "(requires uv 0.9.4 or newer).",
                file=sys.stderr,
            )
        raise SkillError(f"dependency installation failed with exit code {result.returncode}")


def generate_video(
    root: Path,
    subject: str,
    cli_args: list[str],
) -> tuple[list[Path], Path, Path, Path]:
    """Run one traceable CLI task and return only its final video files."""
    try:
        uv = shutil.which("uv")
        if not uv:
            raise SkillError("uv was not found; reopen the terminal or add uv to PATH")
        run_checked([uv, "sync", "--frozen"], cwd=root)
    except (OSError, SkillError):
        # Background callers read the latest result even when setup fails
        # before this run has a task ID or log. Keep uv diagnostics out of it.
        try:
            write_result_manifest(
                root,
                {
                    "status": "failed",
                    "subject": subject,
                    "video_files": [],
                    "error": "uv could not prepare the project dependencies",
                },
            )
        except (OSError, UnicodeError):
            print(
                "Could not update latest-result.json. Ignore any previous result.",
                file=sys.stderr,
            )
        raise

    task_id = str(uuid.uuid4())
    task_dir = runtime_root(root) / "storage" / "tasks" / task_id
    log_dir = root / ".agent-logs" / "moneyprinterturbo-video"
    log_dir.mkdir(parents=True, exist_ok=True)
    log_path = log_dir / f"run-{task_id}.log"
    write_result_manifest(
        root,
        {
            "status": "running",
            "subject": subject,
            "task_id": task_id,
            "task_dir": str(task_dir.resolve()),
            "log_file": str(log_path.resolve()),
            "video_files": [],
        },
    )
    voice_args = (
        []
        if has_cli_option(cli_args, "--voice-name")
        else ["--voice-name", DEFAULT_VOICE_NAME]
    )
    command = [
        uv,
        "run",
        "python",
        "cli.py",
        *cli_args,
        "--video-subject",
        subject,
        "--task-id",
        task_id,
        # Older CLI versions leave voice_name empty and fail during Edge TTS
        # with ``Invalid voice ''``. Supply a stable Chinese voice unless the
        # user has explicitly selected another voice.
        *voice_args,
        # A Skill request must produce a finished video. Force the final stage
        # so forwarded options cannot stop at script, audio, or materials.
        "--stop-at",
        "video",
    ]
    log(f"starting video generation, task ID: {task_id}")
    log(f"full generation log: {log_path}")
    try:
        with log_path.open("w", encoding="utf-8") as log_file:
            result = subprocess.run(
                command,
                cwd=root,
                stdout=log_file,
                stderr=subprocess.STDOUT,
                text=True,
                check=False,
            )
    except OSError as exc:
        error = f"video generation could not start: {exc}; log: {log_path}"
        write_result_manifest(
            root,
            {
                "status": "failed",
                "subject": subject,
                "task_id": task_id,
                "task_dir": str(task_dir.resolve()),
                "log_file": str(log_path.resolve()),
                "video_files": [],
                "error": error,
            },
        )
        raise SkillError(error) from exc
    if result.returncode != 0:
        tail = log_path.read_text(encoding="utf-8", errors="replace").splitlines()[-30:]
        if tail:
            print("\n".join(tail), file=sys.stderr)
        error = (
            f"video generation failed with exit code {result.returncode}; "
            f"log: {log_path}"
        )
        write_result_manifest(
            root,
            {
                "status": "failed",
                "subject": subject,
                "task_id": task_id,
                "task_dir": str(task_dir.resolve()),
                "log_file": str(log_path.resolve()),
                "video_files": [],
                "error": error,
            },
        )
        raise SkillError(error)

    # Match the CLI's render order even when the batch reaches final-10.mp4.
    numbered_videos = []
    for path in task_dir.glob("final-*.mp4"):
        match = re.fullmatch(r"final-([0-9]+)\.mp4", path.name)
        if match and path.is_file() and path.stat().st_size > 0:
            numbered_videos.append((int(match[1]), path))
    videos = [path.resolve() for _, path in sorted(numbered_videos)]
    if not videos:
        error = f"generation completed without a valid final MP4; log: {log_path}"
        write_result_manifest(
            root,
            {
                "status": "failed",
                "subject": subject,
                "task_id": task_id,
                "task_dir": str(task_dir.resolve()),
                "log_file": str(log_path.resolve()),
                "video_files": [],
                "error": error,
            },
        )
        raise SkillError(error)
    result_path = write_result_manifest(
        root,
        {
            "status": "completed",
            "subject": subject,
            "task_id": task_id,
            "task_dir": str(task_dir.resolve()),
            "log_file": str(log_path.resolve()),
            "video_files": [str(video) for video in videos],
        },
    )
    return videos, task_dir.resolve(), log_path.resolve(), result_path


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    root = args.root.expanduser().resolve()
    try:
        ensure_project(root)
        config_path = ensure_config(root)
        apply_environment_config(config_path)
        reuse_existing_llm_provider(config_path)
        provider, missing = missing_config(config_path, args.cli_args)
        if missing:
            write_result_manifest(
                root,
                {
                    "status": "needs_input",
                    "subject": args.subject,
                    "missing": missing,
                },
            )
            return report_missing_config(provider, missing)
        if not validate_pexels_config(config_path, args.cli_args):
            write_result_manifest(
                root,
                {
                    "status": "needs_input",
                    "subject": args.subject,
                    "invalid": ["pexels_api_keys"],
                },
            )
            return report_invalid_pexels_config()
        videos, task_dir, log_path, result_path = generate_video(
            root, args.subject, args.cli_args
        )
    except (OSError, SkillError, urllib.error.URLError, zipfile.BadZipFile) as exc:
        print(f"MPT_ERROR={exc}", file=sys.stderr)
        return 1

    print("MPT_RESULT")
    for video in videos:
        print(f"VIDEO_FILE={video}")
    print(f"TASK_DIR={task_dir}")
    print(f"LOG_FILE={log_path}")
    print(f"RESULT_FILE={result_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
