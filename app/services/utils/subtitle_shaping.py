"""复杂文字（阿拉伯字母、希伯来文、天城文、孟加拉文、泰文与韩文）字幕的整形（shaping）适配层。

阿拉伯文、波斯文、乌尔都文等阿拉伯字母文字必须先按上下文选择字形、连写，
再从右到左排版，才能正确显示；天城文（印地语、马拉地语、梵语、尼泊尔语等）
同样需要 OpenType GSUB/GPOS 整形来完成前置元音符号（如 ि）重排、连字（如 क्ष）
以及上下附标定位，孟加拉文（孟加拉语、阿萨姆语）也一样（如 কি、ক্ষ）；
泰文的声调符号则要抬到上方元音之上（如 ที่）。希伯来文字母不连写，
但同样要从右到左排版。Pillow 只有在带 Raqm 构建时才会整形，而 Windows 等常见安装没有
Raqm，导致阿拉伯字母断开倒序、希伯来文倒序、天城文元音错位与连字失效、泰文声调符号
叠在元音上看不见。韩文音节通常无需整形，但项目原有字体都没有韩文字形，需要逐字符
回退到其他字体，拆开的字母（NFD）也要先组合成音节。

这里把含阿拉伯字母、希伯来文、天城文、孟加拉文、泰文或韩文的字幕交给 khatt（HarfBuzz 整形 + FreeType 光栅化，
由 wheel 自带，不依赖系统库）测量和绘制；khatt 从不调用 Pillow 的文字排版，
因此无论 Pillow 是否带 Raqm，结果都一致，也不会出现二次整形。
其他语言仍走 MoviePy 原生 TextClip，渲染结果保持不变。
"""

from __future__ import annotations

import os
import sys
import unicodedata
from collections.abc import Iterable
from pathlib import Path

import khatt
from khatt.fonts import font_path as khatt_font_path
from khatt.video import TextClip as ShapedTextClip
from loguru import logger

from app import paths

# 阿拉伯字母相关的 Unicode 区块：基本区、补充区、扩展 A/B 以及表现形式 A/B
# （不含 U+FEFF 字节顺序标记）。
_ARABIC_SCRIPT_RANGES = (
    (0x0600, 0x06FF),
    (0x0750, 0x077F),
    (0x0870, 0x089F),
    (0x08A0, 0x08FF),
    (0xFB50, 0xFDFF),
    (0xFE70, 0xFEFC),
)

# 希伯来文字母、元音符号和表现形式，不含新谢克尔符号（₪）。
_HEBREW_SCRIPT_RANGES = (
    (0x0591, 0x05F4),
    (0xFB1D, 0xFB4F),
)

# 天城文（Devanagari）Unicode 区块：基本区、扩展区及扩展-A。
_DEVANAGARI_SCRIPT_RANGES = (
    (0x0900, 0x097F),
    (0xA8E0, 0xA8FF),
    (0x11B00, 0x11B5F),
)

# 孟加拉文字母、元音符号和数字，不含塔卡符号（৳）等货币符号。
_BENGALI_SCRIPT_RANGES = (
    (0x0980, 0x09F1),
    (0x09FC, 0x09FE),
)

# 泰文字母、元音符号和声调符号，不含泰铢符号（฿）。
_THAI_SCRIPT_RANGES = (
    (0x0E01, 0x0E3A),
    (0x0E40, 0x0E4E),
    (0x0E50, 0x0E59),
)

# 韩文字母（谚文）与音节，不含韩元符号（₩）和带圈字母。
_HANGUL_SCRIPT_RANGES = (
    (0x1100, 0x11FF),
    (0x3131, 0x318E),
    (0xA960, 0xA97C),
    (0xAC00, 0xD7A3),
    (0xD7B0, 0xD7FB),
    (0xFFA0, 0xFFDC),
)

_DEVANAGARI_FONT_NAMES = (
    "NotoSansDevanagari-Regular.ttf",
    "NotoSansDevanagari-Bold.ttf",
    "NotoSerifDevanagari-Regular.ttf",
    "Nirmala.ttc",
    "Nirmala.ttf",
    "mangal.ttf",
    "Mangal.ttf",
    "kokila.ttf",
    "utsaah.ttf",
    "aparaj.ttf",
    "Lohit-Devanagari.ttf",
    "Devanagari Sangam MN.ttc",
    "DevanagariMT.ttc",
    "Kohinoor.ttc",
)

# 方向标记：不可见，只决定一行文字作为段落的方向。
RLM = "‏"
LRM = "‎"

# 除 Rubik 外，项目自带字体都不含阿拉伯字形。所选字体缺字时改用 khatt 自带的
# Noto Naskh Arabic（SIL OFL 1.1），它同时覆盖阿拉伯文、波斯文和乌尔都文。
FALLBACK_FONT = "noto-naskh"

# 除 Rubik 外，项目自带字体也不含希伯来字形，而 khatt 自带的 Rubik（SIL OFL 1.1）包含。
HEBREW_FALLBACK_FONT = "rubik"

# 项目自带的 Noto Sans Bengali（SIL OFL 1.1）不含拉丁字母，缺少的字符仍由所选字体绘制。
_BENGALI_FALLBACK_FONT_NAME = "NotoSansBengali-Bold.ttf"

# 项目自带的 Charm 同时包含泰文和拉丁字形，所选字体没有泰文字形时改用它。
_THAI_FALLBACK_FONT_NAME = "Charm-Bold.ttf"

# 项目自带的 Nanum Gothic（SIL OFL 1.1）包含全部现代韩文音节，所选字体没有韩文字形时改用它。
_KOREAN_FALLBACK_FONT_NAME = "NanumGothic-Bold.ttf"


def _in_ranges(char: str, ranges: tuple[tuple[int, int], ...]) -> bool:
    # 字体回退也要覆盖各文字的十进制数字，仍然排除共享标点（如天城文句号 danda）。
    code = ord(char)
    category = unicodedata.category(char)
    return (category[0] in "LMS" or category == "Nd") and any(
        start <= code <= end for start, end in ranges
    )


def _is_arabic_char(char: str) -> bool:
    return _in_ranges(char, _ARABIC_SCRIPT_RANGES)


def _is_hebrew_char(char: str) -> bool:
    return _in_ranges(char, _HEBREW_SCRIPT_RANGES)


def _is_devanagari_char(char: str) -> bool:
    return _in_ranges(char, _DEVANAGARI_SCRIPT_RANGES)


def _is_bengali_char(char: str) -> bool:
    return _in_ranges(char, _BENGALI_SCRIPT_RANGES)


def _is_thai_char(char: str) -> bool:
    return _in_ranges(char, _THAI_SCRIPT_RANGES)


def _is_hangul_char(char: str) -> bool:
    return _in_ranges(char, _HANGUL_SCRIPT_RANGES)


def is_shaped_char(char: str) -> bool:
    """字符是否属于由 khatt 绘制的文字，包括这些文字的数字。"""
    return (
        _is_arabic_char(char)
        or _is_hebrew_char(char)
        or _is_devanagari_char(char)
        or _is_bengali_char(char)
        or _is_thai_char(char)
        or _is_hangul_char(char)
    )


def needs_shaping(text: str | None, font_path: str | None = None) -> bool:
    """字幕是否需要 khatt 整形或补齐所选字体缺少的数字。"""
    digits = []
    for char in text or "":
        if is_shaped_char(char):
            if not char.isdecimal():
                return True
            digits.append(char)
    # 数字本身不需要整形，但逐词字幕可能只含数字，此时也要能使用后备字体。
    if digits and font_path:
        _, fell_back = resolve_font(font_path, "".join(digits))
        return fell_back
    return False


def can_split_words(text: str) -> bool:
    """换行时能否拆开单词。泰文字母和韩文音节互不连写，可以拆开；其他复杂文字不行。"""
    return not any(
        _is_arabic_char(char)
        or _is_hebrew_char(char)
        or _is_devanagari_char(char)
        or _is_bengali_char(char)
        for char in text
    )


def is_thai(text: str) -> bool:
    """文本中需要整形的文字是否只有泰文。"""
    return (
        any(_is_thai_char(char) for char in text)
        and can_split_words(text)
        and not any(_is_hangul_char(char) for char in text)
    )


def _is_korean(text: str) -> bool:
    """文本中需要整形的文字是否只有韩文。"""
    return (
        any(_is_hangul_char(char) for char in text)
        and can_split_words(text)
        and not any(_is_thai_char(char) for char in text)
    )


def _is_bengali(text: str) -> bool:
    """文本中需要整形的文字是否只有孟加拉文。"""
    others = "".join(char for char in text if not _is_bengali_char(char))
    return others != text and not needs_shaping(others)


def _has_rtl_chars(text: str) -> bool:
    return any(unicodedata.bidirectional(char) in ("R", "AL") for char in text)


def is_rtl_paragraph(text: str) -> bool:
    """按第一个强方向字符判断段落方向（Unicode 双向算法 P2/P3 规则）。"""
    for char in text:
        direction = unicodedata.bidirectional(char)
        if direction in ("R", "AL"):
            return True
        if direction == "L":
            return False
    return False


def direction_mark(text: str) -> str:
    """与 ``text`` 段落方向一致的方向标记。

    khatt 把每一行当作独立段落，按行首第一个强方向字符判断方向。仅当段落
    内包含从右到左字符时才需要注入方向标记，避免纯从左到右字幕（如天城文）
    引入不可见方向控制符。
    """
    if not _has_rtl_chars(text):
        return ""
    return RLM if is_rtl_paragraph(text) else LRM


def _break_script_runs(text: str) -> str:
    """让泰文、天城文和孟加拉文从自己的整形分段开始，不与前面的其他文字合并。

    khatt 把连续的从左到右文字作为一段整形，并按其中第一个字母判断整段属于哪种
    文字：``iPhone ที่ซื้อ`` 会按拉丁文整形，声调符号的位置仍然不对。这里在文字切换
    处插入 LRM + RLM：RLM 让 khatt 另起一段，LRM 让前一个词末尾的附标留在原字母上。
    两者不可见、不占宽度，也不改变显示顺序。
    """
    buf: list[str] = []
    run_script = ""
    for char in text:
        if char == "\n":
            run_script = ""
        elif (
            _is_thai_char(char) or _is_devanagari_char(char) or _is_bengali_char(char)
        ):
            if _is_thai_char(char):
                script = "thai"
            else:
                script = "devanagari" if _is_devanagari_char(char) else "bengali"
            if run_script not in ("", script):
                buf.append(LRM + RLM)
            run_script = script
        elif unicodedata.bidirectional(char) == "L":
            run_script = "other"
        buf.append(char)
    return "".join(buf)


def _prepare_khatt_text(text: str | None) -> str:
    """在混合方向行中保护 LTR 附标，避免被 khatt 并入相邻的 RTL 分段。

    khatt 在拆分视觉方向段时，若非 RTL 组合标记（如天城文的 ``ै``、``े``）
    处于空白、标点或行尾之前且同行另一侧存在 RTL 字符，会被归入相邻的 RTL
    分段并因字体不含该附标而被丢弃。在这样的附标簇末尾补一个 LRM（U+200E）
    可让它留在所属 LTR 分段内，同时不改变视觉词序，也不影响纯 RTL 文本。纯 LTR 行
    只按文字分段（见 :func:`_break_script_runs`）。
    """
    if not text or not _has_rtl_chars(text):
        return _break_script_runs(text or "")
    lines: list[str] = []
    for line in text.splitlines(keepends=True):
        if not _has_rtl_chars(line):
            lines.append(_break_script_runs(line))
            continue
        buf: list[str] = []
        in_ltr = False
        length = len(line)
        for index, char in enumerate(line):
            buf.append(char)
            direction = unicodedata.bidirectional(char)
            if direction in ("L", "EN", "AN"):
                in_ltr = char != LRM
            elif direction == "NSM":
                if in_ltr:
                    next_char = line[index + 1] if index + 1 < length else ""
                    next_dir = unicodedata.bidirectional(next_char) if next_char else ""
                    if next_char != LRM and next_dir not in ("NSM", "BN", "L", "EN", "AN"):
                        buf.append(LRM)
                        in_ltr = False
            elif direction == "BN" and char not in (LRM, RLM):
                continue
            else:
                in_ltr = False
        lines.append("".join(buf))
    return "".join(lines)


def _bundled_devanagari_font_dirs() -> list[Path]:
    return [paths.resource_directory("fonts")]


def _system_devanagari_font_dirs() -> list[Path]:
    dirs: list[Path] = []
    if sys.platform == "win32":
        windir = Path(os.environ.get("WINDIR", r"C:\Windows"))
        dirs.append(windir / "Fonts")
    elif sys.platform == "darwin":
        dirs.extend(
            [
                Path("/System/Library/Fonts/Supplemental"),
                Path("/System/Library/Fonts"),
                Path("/Library/Fonts"),
            ]
        )
    else:
        dirs.extend(
            [
                Path("/usr/share/fonts/truetype/noto"),
                Path("/usr/share/fonts/opentype/noto"),
                Path("/usr/share/fonts/noto"),
                Path("/usr/share/fonts/truetype/lohit-devanagari"),
                Path("/usr/share/fonts/truetype/freefont"),
                Path("/usr/share/fonts"),
            ]
        )
    return dirs


def _find_devanagari_fallback_font(
    missing_devanagari: str, extra_dirs: Iterable[str | Path] = ()
) -> str | None:
    """在本地字体目录或系统字体目录中查找能绘制缺失天城文字符的字体。"""
    search_dirs: list[Path] = []
    for raw_dir in (
        *extra_dirs,
        *_bundled_devanagari_font_dirs(),
        *_system_devanagari_font_dirs(),
    ):
        if raw_dir:
            path = Path(raw_dir)
            if path not in search_dirs:
                search_dirs.append(path)

    seen: set[Path] = set()
    for directory in search_dirs:
        if not directory.is_dir():
            continue
        for name in _DEVANAGARI_FONT_NAMES:
            candidate = directory / name
            if candidate in seen or not candidate.is_file():
                continue
            seen.add(candidate)
            try:
                if not khatt.missing_characters(missing_devanagari, str(candidate)):
                    return str(candidate)
            except (KeyError, ValueError, OSError):
                continue
    return None


def _bengali_fallback_font(missing: Iterable[str]) -> str | None:
    """能补上 ``missing`` 中孟加拉文字符的后备字体；没有缺少孟加拉文字符时返回 ``None``。"""
    font = paths.resource_directory("fonts") / _BENGALI_FALLBACK_FONT_NAME
    if not any(_is_bengali_char(char) for char in missing) or not font.is_file():
        return None
    return str(font)


def _thai_fallback_font() -> str | None:
    font = paths.resource_directory("fonts") / _THAI_FALLBACK_FONT_NAME
    return str(font) if font.is_file() else None


def _korean_fallback_font(missing: Iterable[str], text: str) -> str | None:
    """能补上 ``text`` 中 ``missing`` 里韩文字符的后备字体；一个也补不上（如古韩文）时返回 ``None``。

    拆开的字母（NFD）只有按原文顺序才能组合成音节，所以检查原文，而不是逐个检查缺少的字符。
    """
    missing_hangul = {char for char in missing if _is_hangul_char(char)}
    font = paths.resource_directory("fonts") / _KOREAN_FALLBACK_FONT_NAME
    if not missing_hangul or not font.is_file():
        return None
    hangul = "".join(char for char in text if _is_hangul_char(char))
    if missing_hangul <= set(khatt.missing_characters(hangul, str(font))):
        return None
    return str(font)


def _hebrew_fallback_font(missing: Iterable[str]) -> str | None:
    """能补上 ``missing`` 中希伯来字符的后备字体；一个也补不上时返回 ``None``。

    Rubik 没有圣经吟唱符号（taamim）等少数字符，只缺这些字符时不应换掉所选字体。
    """
    missing_hebrew = {char for char in missing if _is_hebrew_char(char)}
    if not missing_hebrew:
        return None
    font = str(khatt_font_path(HEBREW_FALLBACK_FONT))
    if missing_hebrew <= set(khatt.missing_characters("".join(missing_hebrew), font)):
        return None
    return font


def resolve_font(font_path: str, text: str) -> tuple[str, bool]:
    """返回实际用于绘制 ``text`` 的字体文件，以及是否改用了后备字体。

    只在所选字体缺少阿拉伯字母、希伯来文、天城文、孟加拉文、泰文或韩文字形时才回退；缺少的若只是表情符号等
    其他字符，保持用户选择的字体，由 khatt 按原有方式跳过并给出警告。
    """
    prepared = _prepare_khatt_text(text)
    try:
        missing = khatt.missing_characters(prepared, font_path)
    except (KeyError, ValueError) as exc:
        # 字体文件不存在或 khatt 无法读取时，仍然保证字幕可读。
        fallback = _thai_fallback_font() if is_thai(text) else None
        if _is_korean(text):
            fallback = _korean_fallback_font(text, text)
        elif any(_is_devanagari_char(char) for char in text) and not any(
            _is_arabic_char(char) for char in text
        ):
            devanagari_sample = "".join(char for char in text if _is_devanagari_char(char))
            fallback = _find_devanagari_fallback_font(devanagari_sample)
        elif any(_is_hebrew_char(char) for char in text) and not any(
            _is_arabic_char(char) for char in text
        ):
            fallback = str(khatt_font_path(HEBREW_FALLBACK_FONT))
        elif _is_bengali(text):
            fallback = _bengali_fallback_font(text)
        if fallback:
            logger.warning(
                f"cannot check subtitle font glyphs, using {Path(fallback).name}: {exc}"
            )
            return fallback, True
        logger.warning(f"cannot check subtitle font glyphs, using {FALLBACK_FONT}: {exc}")
        return str(khatt_font_path(FALLBACK_FONT)), True
    if any(_is_arabic_char(char) for char in missing):
        return str(khatt_font_path(FALLBACK_FONT)), True
    missing_devanagari = "".join(char for char in missing if _is_devanagari_char(char))
    if missing_devanagari and not any(_is_arabic_char(char) for char in text):
        extra_dirs = (Path(font_path).parent,) if font_path else ()
        fallback = _find_devanagari_fallback_font(missing_devanagari, extra_dirs=extra_dirs)
        if fallback:
            return fallback, True
    if not any(_is_arabic_char(char) for char in text):
        fallback = _hebrew_fallback_font(missing)
        if fallback:
            return fallback, True
    if any(_is_thai_char(char) for char in missing) and is_thai(text):
        fallback = _thai_fallback_font()
        if fallback:
            return fallback, True
    if _is_bengali(text):
        fallback = _bengali_fallback_font(missing)
        if fallback:
            return fallback, True
    if _is_korean(text):
        fallback = _korean_fallback_font(missing, text)
        if fallback:
            return fallback, True
    return font_path, False


def cue_font(shaped_font: str, font_path: str, text: str) -> str:
    """为单条字幕选择主字体。

    同一视频既包含阿拉伯文又包含希伯来文、天城文、孟加拉文、泰文或韩文时，``video_font`` 会为阿拉伯文选定
    ``noto-naskh``；不含阿拉伯文的字幕改用能绘制其文字的字体，避免被主字体拖累为
    空白或使用不匹配的行高。混合字幕仍以 ``shaped_font`` 为主字体并由
    :func:`fallback_fonts` 补全缺失文字。
    """
    prepared = _prepare_khatt_text(text)
    if any(_is_arabic_char(char) for char in text):
        try:
            missing = khatt.missing_characters(prepared, shaped_font)
        except (KeyError, ValueError):
            missing = []
        if not any(_is_arabic_char(char) for char in missing):
            return shaped_font
        resolved, _ = resolve_font(font_path, text)
        return resolved

    letters = "".join(
        char
        for char in text
        if _is_hebrew_char(char)
        or _is_devanagari_char(char)
        or _is_bengali_char(char)
        or _is_thai_char(char)
        or _is_hangul_char(char)
    )
    if letters:
        try:
            missing = khatt.missing_characters(letters, shaped_font)
        except (KeyError, ValueError):
            missing = list(letters)
        if missing:
            resolved, _ = resolve_font(font_path, text)
            return resolved
    return shaped_font


def fallback_fonts(
    shaped_font: str, font_path: str, text: str | None = None
) -> list[str]:
    """绘制整形字幕时，``shaped_font`` 画不出的字符改用哪些字体。

    改用后备字体时，同一条字幕中后备字体没有的字符（例如阿拉伯文、希伯来文、天城文、
    孟加拉文、泰文或韩文后面的中文）仍由用户所选字体绘制，khatt 按字符逐段回退，不会丢字。
    """
    fallbacks: list[str] = []
    if font_path and shaped_font != font_path:
        try:
            khatt_font_path(font_path)
        except (KeyError, ValueError):
            pass  # 所选字体无法读取，resolve_font 已经提示过
        else:
            fallbacks.append(font_path)

    if text:
        prepared = _prepare_khatt_text(text)
        covered = [shaped_font, *fallbacks]
        try:
            remaining = khatt.missing_characters(
                prepared, covered[0], fallback_fonts=covered[1:]
            )
        except (KeyError, ValueError):
            remaining = []
        if any(_is_arabic_char(char) for char in remaining):
            arabic_fallback = str(khatt_font_path(FALLBACK_FONT))
            if arabic_fallback not in covered:
                fallbacks.append(arabic_fallback)
                covered.append(arabic_fallback)
        hebrew_fallback = _hebrew_fallback_font(remaining)
        if hebrew_fallback and hebrew_fallback not in covered:
            fallbacks.append(hebrew_fallback)
            covered.append(hebrew_fallback)
        missing_devanagari = "".join(
            char for char in remaining if _is_devanagari_char(char)
        )
        if missing_devanagari:
            extra_dirs = (Path(font_path).parent,) if font_path else ()
            devanagari_fallback = _find_devanagari_fallback_font(
                missing_devanagari, extra_dirs=extra_dirs
            )
            if devanagari_fallback and devanagari_fallback not in covered:
                fallbacks.append(devanagari_fallback)
        bengali_fallback = _bengali_fallback_font(remaining)
        if bengali_fallback and bengali_fallback not in covered:
            fallbacks.append(bengali_fallback)
        if any(_is_thai_char(char) for char in remaining):
            thai_fallback = _thai_fallback_font()
            if thai_fallback and thai_fallback not in covered:
                fallbacks.append(thai_fallback)
        korean_fallback = _korean_fallback_font(remaining, text)
        if korean_fallback and korean_fallback not in covered:
            fallbacks.append(korean_fallback)

    return fallbacks


def video_font(font_path: str, subtitles: Iterable[str]) -> str:
    """为一条视频的全部整形字幕确定同一个字体。

    逐条字幕各自选择字体时，同一视频中的字幕可能在两种字体之间来回切换，
    因此按全部字幕一次确定；字体回退和无法绘制的字符各提示一次。
    """
    text = "\n".join(
        subtitle for subtitle in subtitles if needs_shaping(subtitle, font_path)
    )
    if not text:
        return font_path
    font, fell_back = resolve_font(font_path, text)
    thai_fallback = _thai_fallback_font()
    hebrew_fallback = str(khatt_font_path(HEBREW_FALLBACK_FONT))
    korean_fallback = _korean_fallback_font(text, text)
    bengali_fallback = _bengali_fallback_font(text)
    logged_devanagari_fallback = False
    if fell_back and font not in (
        thai_fallback,
        hebrew_fallback,
        korean_fallback,
        bengali_fallback,
    ):
        if any(_is_arabic_char(char) for char in text) and font == str(
            khatt_font_path(FALLBACK_FONT)
        ):
            logger.warning(
                f"subtitle font has no Arabic-script glyphs, using {FALLBACK_FONT} "
                f"for Arabic-script subtitles: {font_path}"
            )
        else:
            logged_devanagari_fallback = True
            logger.warning(
                f"subtitle font has no Devanagari glyphs, using {Path(font).name} "
                f"for Devanagari subtitles: {font_path}"
            )
    fallbacks = fallback_fonts(font, font_path, text=text)
    if thai_fallback != font_path and thai_fallback in (font, *fallbacks):
        logger.warning(
            f"subtitle font has no Thai glyphs, using {_THAI_FALLBACK_FONT_NAME} "
            f"for Thai subtitles: {font_path}"
        )
    if hebrew_fallback != font_path and hebrew_fallback in (font, *fallbacks):
        logger.warning(
            f"subtitle font has no Hebrew glyphs, using {HEBREW_FALLBACK_FONT} "
            f"for Hebrew subtitles: {font_path}"
        )
    if korean_fallback not in (None, font_path) and korean_fallback in (font, *fallbacks):
        logger.warning(
            f"subtitle font has no Korean glyphs, using {_KOREAN_FALLBACK_FONT_NAME} "
            f"for Korean subtitles: {font_path}"
        )
    if bengali_fallback not in (None, font_path) and bengali_fallback in (font, *fallbacks):
        logger.warning(
            f"subtitle font has no Bengali glyphs, using {_BENGALI_FALLBACK_FONT_NAME} "
            f"for Bengali subtitles: {font_path}"
        )
    if not logged_devanagari_fallback and any(_is_devanagari_char(char) for char in text):
        arabic_fallback = str(khatt_font_path(FALLBACK_FONT))
        devanagari_fonts = [
            path
            for path in fallbacks
            if path
            not in (
                font_path,
                arabic_fallback,
                hebrew_fallback,
                thai_fallback,
                korean_fallback,
                bengali_fallback,
            )
        ]
        if devanagari_fonts:
            logger.warning(
                f"subtitle font has no Devanagari glyphs, using {Path(devanagari_fonts[0]).name} "
                f"for Devanagari subtitles: {font_path}"
            )
    skipped = khatt.missing_characters(
        _prepare_khatt_text(text), font, fallback_fonts=fallbacks
    )
    if skipped:
        # 例如表情符号：后备字体和所选字体都没有这些字形，绘制时会被跳过。
        logger.warning(
            "characters in shaped subtitles that the subtitle font cannot "
            f"draw are skipped: {''.join(skipped[:20])}"
        )
    return font


def supports_text(font_path: str, text: str) -> bool:
    """实际绘制 ``text`` 的字体（必要时为后备字体加所选字体）能否画出其中全部字符。"""
    font, _ = resolve_font(font_path, text)
    return not khatt.missing_characters(
        _prepare_khatt_text(text),
        font,
        fallback_fonts=fallback_fonts(font, font_path, text=text),
    )


def text_width(
    text: str, font_path: str, font_size: int, fallbacks: Iterable[str] = ()
) -> int:
    """按整形后的实际字形测量单行文本宽度（像素）；``fallbacks`` 见 :func:`fallback_fonts`。"""
    left, _, right, _ = khatt.text_bbox(
        _prepare_khatt_text(text),
        font=font_path,
        size_px=int(font_size),
        fallback_fonts=list(fallbacks),
    )
    return right - left


def text_clip(native, *, shaped_font: str | None = None, **kwargs):
    """创建字幕 TextClip：复杂文字文本由 khatt 绘制，其余交给 ``native``。

    ``native`` 是调用方使用的 MoviePy ``TextClip``，其余文本原样交给它，与改动前
    完全相同。其余参数与 MoviePy 2.2 的 ``TextClip`` 一致。``shaped_font`` 是绘制
    整形文本的字体（见 :func:`video_font`），省略时按 ``font`` 和本段文本确定；
    单条希伯来文、天城文、孟加拉文、泰文或韩文字幕在整条视频主字体不支持该文字时会自动选用对应的后备字体，
    其余缺字由 :func:`fallback_fonts` 补全。
    """
    text = kwargs.get("text")
    font = kwargs.get("font") or ""
    if not needs_shaping(text, font):
        return native(**kwargs)
    active_font = (
        resolve_font(font, text)[0]
        if shaped_font is None
        else cue_font(shaped_font, font, text)
    )
    return ShapedTextClip(
        **{**kwargs, "text": _prepare_khatt_text(text), "font": active_font},
        fallback_fonts=fallback_fonts(active_font, font, text=text),
    )
