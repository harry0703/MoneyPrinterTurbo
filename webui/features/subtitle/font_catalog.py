"""Display labels for subtitle fonts; file IDs remain renderer inputs."""

from collections import Counter
import os
from functools import lru_cache
from pathlib import Path

import freetype

from app.utils.file_security import resolve_path_within_directory

# Windows primary language IDs for the UI locales. Prefer Simplified Chinese
# when both Chinese variants are present in a font.
_LANGUAGE_IDS = {
    "az": 0x2C, "ca": 0x03, "de": 0x07, "en": 0x09, "es": 0x0A,
    "fr": 0x0C, "id": 0x21, "it": 0x10, "ko": 0x12, "pt": 0x16,
    "ru": 0x19, "tr": 0x1F, "vi": 0x2A, "zh": 0x04,
}
_STYLES = {
    "thin": (100, "极细"), "extralight": (200, "特细"),
    "ultralight": (200, "特细"), "light": (300, "细体"),
    "regular": (400, "常规"), "normal": (400, "常规"),
    "book": (400, "常规"), "medium": (500, "中等"),
    "semibold": (600, "半粗"), "demibold": (600, "半粗"),
    "bold": (700, "粗体"), "extrabold": (800, "特粗"),
    "ultrabold": (800, "特粗"), "black": (900, "极粗"),
    "heavy": (900, "极粗"),
}


def _clean(value):
    return " ".join(value.split())


@lru_cache(maxsize=256)
def _font_metadata(path, mtime_ns, size, ctime_ns):
    # The stat fields are part of the cache key, not font metadata. Face 0
    # matches Pillow/MoviePy's default for TTC files.
    face = freetype.Face(path, index=0)
    records = []
    for index in range(face.sfnt_name_count):
        try:
            name = face.get_sfnt_name(index)
            if name.name_id not in (1, 2, 16, 17):
                continue
            if name.platform_id == 0 or (
                name.platform_id == 3 and name.encoding_id in (0, 1, 10)
            ):
                value = name.string.decode("utf-16-be")
            elif name.platform_id == 1 and name.encoding_id == 0:
                value = name.string.decode("mac_roman")
            else:
                continue
            value = _clean(value)
            if value:
                records.append((name.name_id, name.platform_id, name.language_id, value))
        except (UnicodeError, freetype.FT_Exception):
            continue
    family = _clean((face.family_name or b"").decode("utf-8", errors="replace"))
    style = _clean((face.style_name or b"").decode("utf-8", errors="replace"))
    return tuple(records), family, style


def _name(records, ids, language):
    primary = _LANGUAGE_IDS.get(language)
    for name_id in ids:
        matches = []
        for record_id, platform, lang_id, value in records:
            if record_id != name_id:
                continue
            if platform == 3 and primary is not None and lang_id & 0x3FF == primary:
                rank = 0 if language == "zh" and lang_id == 0x804 else 1
            elif language == "en" and platform == 1 and lang_id == 0:
                rank = 2
            else:
                continue
            matches.append((rank, lang_id, value))
        if matches:
            return min(matches)[2]
    return ""


def _style_key(style):
    return "".join(char for char in style.casefold() if char.isalnum())


def font_choices(font_dir, font_ids, language, *, disambiguate=True):
    """Return ordered safe file IDs and localized display labels.

    Keep labels unique for text-only controls. Rich controls can instead
    display the original file ID on a separate line.
    """
    language = language.split("-")[0].lower()
    entries = []
    for font_id in font_ids:
        try:
            path = Path(resolve_path_within_directory(font_dir, font_id))
            stat = path.stat()
        except (OSError, ValueError):
            continue  # Never inspect a symlink that escapes the font directory.
        try:
            records, raw_family, raw_style = _font_metadata(
                str(path), stat.st_mtime_ns, stat.st_size, stat.st_ctime_ns
            )
            family = (
                _name(records, (16, 1), language)
                or _name(records, (16, 1), "en")
                or raw_family
            )
            english_style = _name(records, (17, 2), "en") or raw_style
            style = _name(records, (17, 2), language) or english_style
            weight, translated = _STYLES.get(_style_key(english_style), (400, ""))
            if language == "zh" and translated and _style_key(style) == _style_key(english_style):
                style = translated
            label = f"{family} · {style}" if family and style else family or font_id
        except (OSError, ValueError, freetype.FT_Exception):
            family, weight, label = font_id, 400, font_id
        entries.append((family or font_id, weight, label, font_id))

    entries.sort(key=lambda item: (item[0].casefold(), item[1], item[2].casefold(), item[3]))
    if not disambiguate:
        labels = {font_id: label for _, _, label, font_id in entries}
        return list(labels), labels

    counts = Counter(item[2] for item in entries)
    labels = {
        font_id: f"{label} [{font_id}]" if counts[label] > 1 else label
        for _, _, label, font_id in entries
    }
    # A font's self-reported name may itself look like our disambiguation suffix.
    # In that unusual case the file IDs are the only unambiguous labels.
    if len(set(labels.values())) != len(labels):
        labels = {font_id: font_id for font_id in labels}
    return list(labels), labels


def discover_fonts(font_dir):
    # 字体目录很少变化，但 Streamlit 每次控件交互都会 rerun 页面。短周期缓存
    # 可以避免连续重复 os.walk，同时保证新增字体后最多 30 秒即可被发现。
    fonts = []
    for root, dirs, files in os.walk(font_dir):
        for file in files:
            if file.lower().endswith((".ttf", ".ttc", ".otf")):
                # Keep each option tied to its file, including nested fonts.
                relative_path = os.path.relpath(os.path.join(root, file), font_dir)
                fonts.append(relative_path.replace(os.sep, "/"))
    fonts.sort()
    return fonts
