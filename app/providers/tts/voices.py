"""Normalized voice metadata from existing provider contracts.

Never send a label, inferred field or normalized display name to synthesis.
Unknown formats keep their exact value as the label; no remote calls here.
"""
from dataclasses import dataclass
import re


@dataclass(frozen=True)
class VoiceOption:
    value: str
    label: str
    locale: str = ""
    gender: str = ""
    model: str = ""
    kind: str = ""
    detail: str = ""


_AZURE_NAME = re.compile(
    r"^([a-z]{2,3}(?:-[A-Z][a-z]{3})?-[A-Z]{2})-(.+)Neural(-V2)?-(Female|Male)$"
)
_FISH_BUILTINS = {
    "fish_audio:2324c907b9a94c64ab4afb941e5b3408:Clear Female-Female": ("Clear Female", "Female"),
    "fish_audio:7b6131ba75ba47c98a46c847db729ab6:Clear Male-Male": ("Clear Male", "Male"),
}


def _gender_suffix(name):
    base, separator, suffix = name.rpartition("-")
    if separator and base and suffix in {"Male", "Female"}:
        return base, suffix
    return name, ""


def _describe_voice(provider, value, minimax_labels, minimax_types, gemini_styles):
    if provider in {"azure-tts-v1", "azure-tts-v2"}:
        match = _AZURE_NAME.fullmatch(value)
        if match:
            locale, name, version, gender = match.groups()
            if bool(version) == (provider == "azure-tts-v2"):
                return VoiceOption(value, name, locale=locale, gender=gender)
    elif provider == "siliconflow" and value.startswith("siliconflow:"):
        _, _, tail = value.partition(":")
        model, separator, voice = tail.partition(":")
        if model and separator and voice and ":" not in voice:
            name, gender = _gender_suffix(voice)
            if gender and "-" not in name:
                return VoiceOption(value, name, gender=gender, model=model)
    elif provider == "gemini-tts" and value.startswith("gemini:"):
        name, _, style = value.removeprefix("gemini:").partition("-")
        if name in gemini_styles and style == gemini_styles[name]:
            return VoiceOption(value, name, detail=style)
    elif provider == "mimo-tts" and value.startswith("mimo:"):
        name, gender = _gender_suffix(value.removeprefix("mimo:"))
        if name and gender and ":" not in name and "-" not in name:
            return VoiceOption(value, name, gender=gender)
    elif provider == "minimax-tts" and value.startswith("minimax:"):
        identity = value.removeprefix("minimax:")
        if identity:
            kind = minimax_types.get(value, "")
            if kind not in {"system", "voice_cloning", "voice_generation"}:
                kind = ""
            return VoiceOption(value, minimax_labels.get(value) or identity, kind=kind)
    elif provider == "elevenlabs" and value.startswith("elevenlabs:"):
        parts = value.split(":", 2)
        if len(parts) == 3 and parts[1] and parts[2]:
            return VoiceOption(value, parts[2])
    elif provider in {"chatterbox", "kokoro"} and value.startswith(provider + ":"):
        name = value.split(":", 1)[1]
        if name:
            # Both existing dispatchers explicitly recognize terminal gender
            # suffixes. Never strip an interior occurrence from a custom name.
            label, gender = _gender_suffix(name)
            return VoiceOption(value, label, gender=gender)
    elif provider == "fish_audio" and value.startswith("fish_audio:"):
        if value in _FISH_BUILTINS:
            label, gender = _FISH_BUILTINS[value]
            return VoiceOption(value, label, gender=gender)
        parts = value.split(":", 2)
        if len(parts) == 3 and parts[1] and parts[2]:
            # Custom names are opaque, including colons and gender-like words.
            return VoiceOption(value, parts[2])
    elif provider == "voxcpm" and value.startswith("voxcpm:"):
        identity = value.removeprefix("voxcpm:")
        if identity:
            return VoiceOption(value, identity)
    elif provider == "aniwaffle" and value.startswith("aniwaffle:"):
        parts = value.split(":", 2)
        if len(parts) == 3 and parts[1] and parts[2]:
            return VoiceOption(value, parts[2])
    elif provider == "useapi-kling" and value.startswith("useapi-kling:"):
        parts = value.split(":", 2)
        if len(parts) == 3 and parts[1] and parts[2]:
            return VoiceOption(value, parts[2])
    elif provider == "useapi-minimax" and value.startswith("useapi-minimax:"):
        parts = value.split(":", 2)
        if len(parts) == 3 and parts[1] and parts[2]:
            # The label after the voice id reads "Name (Language)-Gender".
            label, gender = _gender_suffix(parts[2])
            return VoiceOption(value, label, gender=gender)
    elif provider == "useapi-mureka" and value.startswith("useapi-mureka:"):
        parts = value.split(":", 2)
        if len(parts) == 3 and parts[1] and parts[2]:
            return VoiceOption(value, parts[2])
    elif provider == "useapi-vids" and value.startswith("useapi-vids:"):
        name, _, style = value.removeprefix("useapi-vids:").partition("-")
        if name:
            return VoiceOption(value, name, detail=style)
    return VoiceOption(value, value)


def describe_voices(provider, values, *, minimax_labels=None, minimax_types=None,
                    gemini_styles=None):
    """Retain each nonempty string verbatim, deduplicating only exact IDs."""
    options = []
    seen = set()
    for value in values:
        if not isinstance(value, str) or not value.strip() or value in seen:
            continue
        seen.add(value)
        options.append(_describe_voice(
            provider, value, minimax_labels or {}, minimax_types or {}, gemini_styles or {},
        ))
    return options


def parse_voice_name(name: str):
    # zh-CN-XiaoyiNeural-Female
    # zh-CN-YunxiNeural-Male
    # zh-CN-XiaoxiaoMultilingualNeural-V2-Female
    name = name.strip()
    # Qualified IDs belong to their provider. Gender/style display labels are
    # parsed by each provider adapter, not rewritten inside an opaque voice ID.
    if ":" not in name:
        name = name.removesuffix("-Female").removesuffix("-Male")
    return name


def is_azure_v2_voice(voice_name: str):
    voice_name = parse_voice_name(voice_name)
    if ":" not in voice_name and voice_name.endswith("-V2"):
        return voice_name.removesuffix("-V2").strip()
    return ""
