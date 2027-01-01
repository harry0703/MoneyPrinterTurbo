import json
import math
import os
import re
import shutil
import subprocess
from functools import lru_cache
from pathlib import Path
import threading
from typing import Any, Iterable
import unicodedata
from uuid import uuid4

from loguru import logger

from app import paths
from app.models import const


def get_response(status: int, data: Any = None, message: str = ""):
    obj = {
        "status": status,
    }
    if data is not None:
        obj["data"] = data
    if message:
        obj["message"] = message
    return obj


def to_json(obj):
    try:
        # Define a helper function to handle different types of objects
        def serialize(o):
            # If the object is a serializable type, return it directly
            if isinstance(o, (int, float, bool, str)) or o is None:
                return o
            # If the object is binary data, convert it to a base64-encoded string
            elif isinstance(o, bytes):
                return "*** binary data ***"
            # If the object is a dictionary, recursively process each key-value pair
            elif isinstance(o, dict):
                return {k: serialize(v) for k, v in o.items()}
            # If the object is a list or tuple, recursively process each element
            elif isinstance(o, (list, tuple)):
                return [serialize(item) for item in o]
            # If the object is a custom type, attempt to return its __dict__ attribute
            elif hasattr(o, "__dict__"):
                return serialize(o.__dict__)
            # Return None for other cases (or choose to raise an exception)
            else:
                return None

        # Use the serialize function to process the input object
        serialized_obj = serialize(obj)

        # Serialize the processed object into a JSON string
        return json.dumps(serialized_obj, ensure_ascii=False, indent=4)
    except Exception as e:
        logger.error(f"failed to serialize object to json: {str(e)}")
        return None


def get_uuid(remove_hyphen: bool = False):
    u = str(uuid4())
    if remove_hyphen:
        u = u.replace("-", "")
    return u


_CLIP_SPEED_MIN = 0.5
_CLIP_SPEED_MAX = 2.0


def normalize_clip_speed(value, default: float = 1.0) -> float:
    """将片段播放速度归一化到 WebUI 支持的安全范围。"""
    try:
        speed = float(value)
    except (TypeError, ValueError):
        return default

    # NaN 会绕过普通的大小比较，并在 MoviePy 计算 duration 时传播；无穷值也不
    # 是合法用户输入。两者统一回退默认值，保证 API 和内部直接调用都不会生成
    # 无效时间线。零值和负值同样无法表示正常播放速度。
    if not math.isfinite(speed) or speed <= 0:
        return default

    return min(max(speed, _CLIP_SPEED_MIN), _CLIP_SPEED_MAX)


def clip_playback_duration(source_duration: float, max_clip_duration: float,
                           clip_speed: float) -> float:
    """用已归一化的播放速度计算一段素材在成片中覆盖的秒数。"""
    return min(max_clip_duration, source_duration / clip_speed)


def root_dir():
    return str(paths.runtime_root())


def storage_dir(sub_dir: str = "", create: bool = False):
    d = str(paths.storage_root())
    if sub_dir:
        d = os.path.join(d, sub_dir)
    if create:
        os.makedirs(d, exist_ok=True)

    return d


def resource_dir(sub_dir: str = ""):
    return str(paths.resource_directory(sub_dir))


def task_dir(sub_dir: str = ""):
    d = os.path.join(storage_dir(), "tasks")
    if sub_dir:
        d = os.path.join(d, sub_dir)
    os.makedirs(d, exist_ok=True)
    return d


def font_dir(sub_dir: str = ""):
    d = resource_dir("fonts")
    if sub_dir:
        d = os.path.join(d, sub_dir)
    os.makedirs(d, exist_ok=True)
    return d


def song_dir(sub_dir: str = ""):
    d = resource_dir("songs")
    if sub_dir:
        d = os.path.join(d, sub_dir)
    os.makedirs(d, exist_ok=True)
    return d


def public_dir(sub_dir: str = ""):
    d = resource_dir("public")
    if sub_dir:
        d = os.path.join(d, sub_dir)
    os.makedirs(d, exist_ok=True)
    return d


def get_ffmpeg_binary() -> str:
    """
    解析当前进程应该使用的 FFmpeg 可执行文件。

    增加原因：
    1. 视频编码、静音音频生成、pydub 音频转码都依赖 FFmpeg；
    2. Windows 便携包、Docker 和用户自定义安装目录经常出现 PATH 不一致；
    3. 集中解析可以让所有调用方使用同一套优先级，减少某条链路能跑、
       另一条链路找不到 FFmpeg 的现场问题。

    优先级：
    1. IMAGEIO_FFMPEG_EXE：MoviePy/imageio 约定的显式配置；
    2. 系统 PATH 中的 ffmpeg；
    3. imageio-ffmpeg 依赖提供的内置二进制；
    4. 字符串 "ffmpeg" 兜底，交给 subprocess 在运行时暴露更具体错误。
    """
    configured_ffmpeg = os.environ.get("IMAGEIO_FFMPEG_EXE")
    if configured_ffmpeg:
        # Expand the home-directory shorthand ("~") and any
        # environment-variable references ("$VAR" / "${VAR}") before
        # handing the value to subprocess. The check_ffmpeg_ready
        # probe and every FFmpeg call would otherwise fail on the
        # first run for any user who set the variable to a path
        # under their home directory. Absolute paths are unaffected.
        expanded_ffmpeg = os.path.expanduser(os.path.expandvars(configured_ffmpeg))
        if expanded_ffmpeg != configured_ffmpeg:
            # MoviePy/imageio-ffmpeg read IMAGEIO_FFMPEG_EXE directly
            # from os.environ, so write the expanded path back before
            # MoviePy resolves it; otherwise the pre-check passes but
            # ColorClip.write_videofile() still fails with
            # FileNotFoundError on the raw value (issue #1662).
            os.environ["IMAGEIO_FFMPEG_EXE"] = expanded_ffmpeg
        return expanded_ffmpeg

    system_ffmpeg = shutil.which("ffmpeg")
    if system_ffmpeg:
        return system_ffmpeg

    try:
        import imageio_ffmpeg

        bundled_ffmpeg = imageio_ffmpeg.get_ffmpeg_exe()
        if bundled_ffmpeg:
            return bundled_ffmpeg
    except Exception as exc:
        logger.warning(f"failed to resolve bundled ffmpeg binary: {str(exc)}")

    return "ffmpeg"


_FFMPEG_INSTALL_HINT = (
    "Install FFmpeg on your system, or set app.ffmpeg_path in config.toml to "
    "the full path of an ffmpeg executable (e.g. downloaded from "
    "https://www.gyan.dev/ffmpeg/builds/)."
)


def check_ffmpeg_ready(timeout: int = 10) -> bool:
    """
    在真正开始生成视频之前提前探测 FFmpeg 是否可用。

    增加原因：
    此前 FFmpeg 缺失/不可用只会在视频合成、静音音轨生成等环节里，以
    ``RuntimeError: No ffmpeg exe could be found`` 或 subprocess 报错的形式
    出现，用户往往要等到任务跑了大半才第一次看到这个报错，且报错本身
    不会指向任何解决办法。这里在共享任务流水线（app/services/task.py 的
    ``_run_pipeline``）里提前做一次探测，尽早给出可操作的英文提示（与项目
    里其他 logger.warning 的用语习惯保持一致），API、CLI、WebUI 都会经过
    这条流水线，因此三条路径能统一生效。

    仅做一次轻量的 ``-version`` 调用，不会触发下载或改变主流程；
    调用方需要把返回值当作硬性前置条件——项目锁定的 imageio-ffmpeg==0.6.0
    并不会在真正使用时自动补下载一个可用的二进制，因此检测失败必须让
    需要 FFmpeg 的阶段直接终止，而不是继续跑到视频合成才失败。
    """
    ffmpeg_bin = get_ffmpeg_binary()
    try:
        completed = subprocess.run(
            [ffmpeg_bin, "-version"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=timeout,
        )
    except FileNotFoundError:
        logger.warning(
            f"no usable ffmpeg executable found (tried: {ffmpeg_bin}). "
            f"{_FFMPEG_INSTALL_HINT}"
        )
        return False
    except Exception as exc:
        logger.warning(
            f"failed to probe ffmpeg ({ffmpeg_bin}): {exc}. {_FFMPEG_INSTALL_HINT}"
        )
        return False

    if completed.returncode != 0:
        logger.warning(
            f"ffmpeg ({ffmpeg_bin}) probe exited with status {completed.returncode}; "
            f"video generation may fail later. {_FFMPEG_INSTALL_HINT}"
        )
        return False

    logger.info(f"ffmpeg check passed, using: {ffmpeg_bin}")
    return True


def run_in_background(func, *args, **kwargs):
    def run():
        try:
            func(*args, **kwargs)
        except Exception as e:
            logger.error(f"run_in_background error: {e}", exc_info=True)

    thread = threading.Thread(target=run, daemon=False)
    thread.start()
    return thread


def time_convert_seconds_to_hmsm(seconds) -> str:
    # Round once to whole milliseconds and derive every field from that value.
    # Truncating float products such as 2.01 * 1000 == 2009.999... wrote cue
    # boundaries one millisecond early.
    total_milliseconds = int(round(seconds * 1000))
    hours, remainder = divmod(total_milliseconds, 3_600_000)
    minutes, remainder = divmod(remainder, 60_000)
    seconds, milliseconds = divmod(remainder, 1000)
    return "{:02d}:{:02d}:{:02d},{:03d}".format(hours, minutes, seconds, milliseconds)


def text_to_srt(idx: int, msg: str, start_time: float, end_time: float) -> str:
    start_time = time_convert_seconds_to_hmsm(start_time)
    end_time = time_convert_seconds_to_hmsm(end_time)
    srt = """%d
%s --> %s
%s
        """ % (
        idx,
        start_time,
        end_time,
        msg,
    )
    return srt


def str_contains_punctuation(word):
    for p in const.PUNCTUATIONS:
        if p in word:
            return True
    return False


# Abbreviations in the scripts of India, Bangladesh, Nepal and Sri Lanka: spelled letters, as in
# "बी.जे.पी. ने", "एम.ए. पास", "৫ কি.মি. দূরে" and "எம்.ஜி.ஆர்.", and titles before a name, as in
# "डॉ. शर्मा", "श्री. पाटील" and "মো. রহিম". Units are also written "5 कि.मी दूर". Python counts
# the vowel signs as neither letters nor word characters, so the rules for letters below do not
# see them. The languages end a sentence with a verb, so a dot after such an abbreviation ends
# one only when no letter or digit follows.
_INDIC_VIRAMAS = "\u094d\u09cd\u0a4d\u0acd\u0b4d\u0bcd\u0c4d\u0ccd\u0d4d\u0dca"
_INDIC_MARK = r"(?:(?=[\u0900-\u0dff\u200c\u200d])(?![\u0964\u0965\u0970])\W)"
_INDIC_LETTER = (
    rf"(?:(?<![{_INDIC_VIRAMAS}\u200d])(?=[\u0900-\u0dff])[^\W\d_])"
    rf"(?:{_INDIC_MARK}|(?<=[{_INDIC_VIRAMAS}\u200d])(?=[\u0900-\u0dff])[^\W\d_])*"
)
_INDIC_ABBREVIATION = re.compile(
    rf"(?<![\w.\u0900-\u0963\u0971-\u0dff\u200d])"
    rf"(?:(?:{_INDIC_LETTER}){{1,3}}\.){{2,}}"
    r"|(?<![\w.\u0900-\u0963\u0971-\u0dff\u200d])"
    r"(?:(?:डॉ|डा|प्रो|प्रा|पं|मो|श्री|स्व|कु|ডা|ড|মো|মোসা)\.(?=[ \t\u00a0\u202f]*[^\W\d_])"
    r"|(?:(?:कि|से|मि)\.(?=मी|ग्रा|ली)|(?:কি|সে|মি)\.(?=মি|গ্রা|লি)))"
    # Hindi units, rupees and years written with one dot, as in "72.7 मी. है", "500 रु. में" and
    # "1903 ई. में". They only count after a digit: "से" and "मि" also start or are other words.
    # "326 ई.पू." and "5 मि.मी." have more than one dot and are spelled letters, as above.
    r"|\d[ \t\u00a0\u202f]*(?:किमी|सेमी|मिमी|मी|किग्रा|मिग्रा|ग्रा|मिली|ली|फु|इं|घं|मि|से|रु|रू|ई)"
    r"\.(?![^\W\d_])"
)
_INDIC_TEXT_AFTER_DOT = re.compile(r"[ \t\u00a0\u202f]*(?=[\u0900-\u0dff\d])\w")
# Thai and Lao letters, vowel signs and tone marks. The repetition marks ๆ and ໆ
# and the abbreviation marks ฯ and ຯ are left out: a space next to them is inside
# a sentence, as in "เด็ก ๆ ชอบ" and "กรุงเทพฯ เป็น".
_THAI_OR_LAO_LETTER = (
    r"[\u0E01-\u0E2E\u0E30-\u0E3A\u0E40-\u0E45\u0E47-\u0E4E"
    r"\u0E81-\u0EAE\u0EB0-\u0EBD\u0EC0-\u0EC4\u0EC8-\u0ECE\u0EDC-\u0EDF]"
)
# Thai and Lao separate sentences with a space instead of a full stop. A space
# next to a number or a word in Latin letters is part of the sentence.
_THAI_OR_LAO_SENTENCE_SPACE = re.compile(
    rf"(?<={_THAI_OR_LAO_LETTER})\s+(?={_THAI_OR_LAO_LETTER})"
)
_ABBREVIATION_SPACE = re.compile(r"[ \t\u00a0\u202f]+")
# Titles that stand before a name, as in "Mr. Smith", "Dr. Walker" and "Mt. Everest". "St." and
# "Jr." are left out: they can end a sentence, as in "Our shop is on Main St. We open at 9."
# The second row has ranks and offices, as in "Gen. Patton" and "Sen. Warren".
# The third row is Portuguese and Spanish, as in "a Dra. Ana", "la Srta. López" and "Sto. Antônio".
# The fourth row is Italian, as in "il Sig. Rossi", "il Dott. Bianchi" and "l'Avv. Greco".
# The last row is Russian, as in "проф. Иванов" and "акад. Павлов".
_TITLE_BEFORE_NAME = re.compile(
    r"(?<!\w)(?:Mr|Mrs|Ms|Dr|Prof|Mt"
    r"|Gen|Lt|Col|Maj|Capt|Sgt|Adm|Sen|Gov|Rep|Rev"
    r"|Srs|Sres|Sra|Sras|Srta|Srtas|Dra|Dras|Profa|Profas|Sta|Sto|Dña"
    r"|Doç|Uzm|Sn|Sig|Sigg|Dott|Avv|Ing"
    r"|[Пп]роф|[Аа]кад)$"
)
# Russian "г." and "ул." before the name of a city or a street, as in "в г. Казань" and "На ул.
# Ленина". They count at the start of a line, and "г." after a word and "ул." after a preposition.
# After a number, as in "2025 г." and "1930-е г.", "г." is a year or grams, and in "на Тверской
# ул." and "на 3-й ул." the name comes first: these can end a sentence.
_RUSSIAN_PLACE_BEFORE_NAME = re.compile(
    r"^\s*(?:[Гг]|[Уу]л)$|(?<![\w-])[\u0400-\u04ff-]+[ \t\u00a0\u202f]+г$"
    r"|(?<![\w-])(?:[Нн]а|[Пп]о|[Сс]|[Оо]т|[Дд]о|[Ии]з?)[ \t\u00a0\u202f]+ул$"
)
# "Sr." is a title before a name in Portuguese and Spanish, as in "O Sr. Silva" and "El Sr.
# García", but in English it stands after one and can end a sentence: "He met Ken Griffey Sr. He
# smiled." It counts as a title at the start of a sentence, and after a lowercase word or an article
# or greeting that starts a sentence. "p. ex." and "p. ej." are "e.g.", and have more after them.
_PORTUGUESE_OR_SPANISH_ABBREVIATION = re.compile(
    r"(?:^[^\S\n]*|[.!?…][^\S\n]+"
    r"|(?<!\w)(?:[a-zß-öø-ÿ]+|O|Ao|Do|El|Al|Del|Caro|Prezado|Estimado|Querido)[^\S\n]+)"
    r"[\"'“‘«(¿¡]*(?P<sr>Sr\.)(?=[ \t\u00a0\u202f])"
    r"|(?<![\w.])(?P<example>[Pp]\.[ \t\u00a0\u202f]*e[xj]\.)(?=[ \t\u00a0\u202f])",
    re.MULTILINE,
)
# Russian "т. е." ("i.e.") and "т. к." ("because") have more after them. "и т. д." and "и т. п."
# ("etc.") can end a sentence, so only their first dot is inside one. So can "до н. э." ("BC").
_RUSSIAN_ABBREVIATION = re.compile(
    r"(?<![\w.])[Тт]\.(?:[ \t\u00a0\u202f]+(?:[ек]\.(?=[ \t\u00a0\u202f])|(?=[дп]\.)))"
    r"|(?<![\w.])[Нн]\.(?=[ \t\u00a0\u202f]+э\.)"
)
# Abbreviations that always have more of their sentence after them, as in "Python vs. Go",
# "a fast language, e.g. Rust" and "a cool room, i.e. below 20 degrees". "etc.", "a.m." and
# "U.S." are left out: they can end a sentence.
_ABBREVIATION_INSIDE_SENTENCE = re.compile(r"(?<![\w.])(?:vs|e\.g|i\.e)$", re.IGNORECASE)
# Abbreviations that can end a sentence, as in "She moved to the U.S. He stayed." and
# "We open at 9 a.m. Come early." Before a lowercase word they cannot end one:
# "The U.S. economy grew", "9 a.m. sharp" and "pens, etc. and notebooks" are one sentence.
# So are "A.I. is here" and "a Ph.D. in physics": letters with dots between them are
# always an abbreviation. The second row is Russian, as in "в 2025 г. в Москве", "XIX в. люди",
# "до н. э. в Риме", "10 тыс. рублей", "5 мин. в день" and "и др. страны". The third row is
# Turkish: "19. yy. sonunda" is "at the end of the 19th c."
_ABBREVIATION_BEFORE_LOWERCASE = re.compile(
    r"(?<![\w.])(?:(?:[^\W\d_]{1,2}\.)+[^\W\d_]{1,2}|etc|approx|Inc|Ltd|Corp|Co|Jr|Sr)$"
    r"|(?<![^\W\d])(?<!\.)(?:гг?|вв?|э|тыс|млн|млрд|руб|коп|чел|мин|сек|ч|др|пр)$"
    r"|(?<!\w)yy$",
    re.IGNORECASE,
)
# What joins such an abbreviation to the rest of its word, as in "U.S.-based", "U.S.–China",
# "9 a.m.-5 p.m." and "the U.S.'s economy".
_ABBREVIATION_SUFFIX = re.compile(r"[-‐‑–'’](?=\w)")
# Abbreviations that stand before a number, as in "the No. 1 seller", "Fig. 3",
# "Vol. 2", "p. 10", "approx. 50" and the date "Jan. 5, 2026". They only count before a
# digit. Only "p.", "pp." and "approx." can start with a lowercase Latin letter,
# so "He said no. 5 people had already left." still splits after "no".
_ABBREVIATION_BEFORE_NUMBER = re.compile(
    r"(?<!\w)(?:Nos?|Fig|Vol|Ch|Rs|Jan|Feb|Mar|Apr|Jun|Jul|Aug|Sept|Sep|Oct|Nov|Dec|pp?|[Aa]pprox)$"
    r"|(?<!\w)(?:[Сс]тр|[Тт]абл)$"
    # Turkish "BC", as in "M.Ö. 753". "M.S." ("AD") is left out: in English it is a degree.
    r"|(?<!\w)M\.Ö$"
    # Exclude Devanagari marks that \w misses, like the vowel sign before रु in बेंगलुरु.
    # नं, क्र and पृ are "No.", "Sr. No." and "p.", as in "नं. 1", "क्र. 5" and "पृ. 12".
    r"|(?<![\w\u0900-\u097f])(?:रु|रू|नं|क्र|पृ)$"
)
# Two or more initials before a name, as in "J. K. Rowling" and "George R. R. Martin". One
# initial counts only at the start of a line, as in "J. Robert Oppenheimer": elsewhere a letter
# can end a sentence, as in "This is plan B. We go now." Initials without a space between them, as
# in "J.K. Rowling", count at the start of a sentence: elsewhere "the U.S. He stayed" looks the same.
# There "U.S. He stayed." can still be two sentences, so common abbreviations are left out.
_INITIALS_BEFORE_NAME = re.compile(
    r"(?:^[^\S\n]*(?:[^\W\d_]\.[^\S\n])+|(?<![\w.])(?:[^\W\d_]\.[^\S\n]){2,}"
    r"|(?:^[^\S\n]*|(?<=[.!?…][^\S\n]))"
    r"(?!(?:U\.[SKN]|U\.S\.A|U\.A\.E|E\.U|D\.C|L\.A|N\.Y|A\.I|T\.V|[AP]\.M)\.[^\S\n])"
    r"(?:[^\W\d_]\.){2,3}[^\S\n])(?=[^\W\d_])",
    re.MULTILINE,
)
# The number of a list item at the start of a line, as in "1. Drink water", "2.多喝水" and
# "3、早点睡". "3. 2. 1. Go" counts down, and "1.5 litres" is a decimal: neither is a list.
_LIST_ITEM_NUMBER = re.compile(
    r"^[^\S\n]*\d{1,2}(?:\.(?!\d)|、)(?=[^\S\n]*(?!\d{1,2}[.、]\D)\S)", re.MULTILINE
)
# A dot after a number makes it an ordinal in Turkish, as in "19. yüzyılda" ("in the 19th
# century") and "3. sırada" ("in 3rd place"), and in Czech or Norwegian, as in "5. května" and
# "17. mai". It ends no sentence before a lowercase word. Before a capital letter it can: "Puanı 10.
# Sonra güldü." ("The score is 10. Then she smiled.") "Dünya Savaşı" ("World War") is the one name
# that counts. Numbers with four digits are mostly years and are left out, and so is the countdown
# "3. 2. 1. go". A single Roman numeral, as in "plan V.", counts only before "yüzyıl" and that name.
_ORDINAL_BEFORE_WORD = re.compile(
    r"(?<![\w.,:])(?<!\d\.[ \t\u00a0\u202f])(?P<number>\d{1,3}|[IVX]{1,6})\.[ \t\u00a0\u202f]+"
    r"(?:(?P<name>yüzyıl|Dünya[ \t\u00a0\u202f]+Savaş)|(?P<word>[^\W\d_]+))"
)
# A name that ends in a digit, as in "Web3.js" and "mp3.com". A plain number, as in "42.", can
# end a sentence.
_NAME_WITH_DIGIT = re.compile(r"[A-Za-z][A-Za-z0-9-]*[0-9]$")
# The dot of a decimal without a leading zero, as in ".5 kg", "$.99" and "(-.75 percent)". In
# "Sales rose 50%.2025 was better" the dot ends the sentence.
_LEADING_DECIMAL_DOT = re.compile(
    r"(?:(?<!\S)[(\[{\"'“‘«„~+\-−±]*|[$€£¥₹])\.(?=\d)"
)
# The dot that starts a name, as in ".NET", ".env" and "(.mp4)". A capital and a lowercase
# letter after it are a sentence with its space on the wrong side: "It is done .Now we rest."
_LEADING_NAME_DOT = re.compile(r"(?<!\S)[(\[{\"'“‘«„]*\.(?=[a-z]|[A-Z]{2}|Net\b)")
# Brackets that close text before them wherever they stand.
_CLOSING_BRACKETS = ")]}）］｝」』】》〉"
# The mark that opens the quotation a closing quote mark closes. A straight quote mark opens
# and closes with the same character. « and », “ and „ and ‘ and ‚ can each close the other:
# French opens with « and German with », and English opens with “ and German with „.
_QUOTE_OPENERS = {
    '"': '"', "'": "'", "”": "“", "’": "‘", "»": "«", "«": "»", "“": "„", "‘": "‚",
}
_BOTH_WAYS_QUOTE_MARKS = "«»“‘"
_TRACKED_QUOTE_MARKS = frozenset(_QUOTE_OPENERS) | frozenset(_QUOTE_OPENERS.values())
_SPACES_BEFORE_GUILLEMET = " \u00a0\u202f"
_SINGLE_CHARACTER_PUNCTUATIONS = frozenset(p for p in const.PUNCTUATIONS if len(p) == 1)


def _find_indic_dots(s):
    """Return the positions of the dots in "बी.जे.पी." and "डॉ. शर्मा" that end no sentence."""
    return {
        index
        for match in _INDIC_ABBREVIATION.finditer(s)
        for index in range(*match.span())
        if s[index] == "."
        and (index < match.end() - 1 or _INDIC_TEXT_AFTER_DOT.match(s, index + 1))
    }


def _find_initial_dots(s):
    """Return the positions of the dots after initials that stand before a name."""
    return {
        index
        for match in _INITIALS_BEFORE_NAME.finditer(s)
        if all(c.isupper() for c in match.group() + s[match.end()] if c.isalpha())
        for index in range(match.start(), match.end())
        if s[index] == "."
    }


def _find_ordinal_dots(s):
    """Return the positions of the dots in "19. yüzyılda" and "2. Dünya Savaşı"."""
    return {
        match.end("number")
        for match in _ORDINAL_BEFORE_WORD.finditer(s)
        if match["name"]
        or (match["word"].islower() and match["number"] not in ("I", "V", "X"))
    }


def _find_portuguese_or_spanish_dots(s):
    """Return the positions of the dots in "Sr." before a name and in "p. ex." and "p. ej."."""
    return {
        index
        for match in _PORTUGUESE_OR_SPANISH_ABBREVIATION.finditer(s)
        for index in range(*match.span("sr" if match["sr"] else "example"))
        if s[index] == "."
    }


def _find_russian_dots(s):
    """Return the positions of the dots inside "т. е.", "т. к.", "т. д.", "т. п." and "н. э."."""
    return {
        index
        for match in _RUSSIAN_ABBREVIATION.finditer(s)
        for index in range(*match.span())
        if s[index] == "."
    }


def _is_word_character(char):
    return char.isalnum() or char == "_"


def _track_quote(open_quotes, s, index):
    """
    Note the quote mark at ``s[index]``: ``open_quotes`` counts the quotations still open.

    An apostrophe inside a word, as in "don't" and "it’s", is no quote mark, and neither is
    one after a word when no quotation is open, as in "the dogs' toys". A curly closing mark
    with no quotation open for it opens nothing and closes nothing.
    """
    char = s[index]
    after_word = index > 0 and _is_word_character(s[index - 1])
    if char in ("'", "’") and after_word:
        if index < len(s) - 1 and _is_word_character(s[index + 1]):
            return
        if char == "'" and not open_quotes.get("'", 0):
            return
    opener = _QUOTE_OPENERS.get(char)
    if opener is None:
        open_quotes[char] = open_quotes.get(char, 0) + 1
    elif opener == char:
        open_quotes[char] = 1 - open_quotes.get(char, 0)
    elif open_quotes.get(opener, 0):
        open_quotes[opener] -= 1
    elif char in _BOTH_WAYS_QUOTE_MARKS:
        open_quotes[char] = open_quotes.get(char, 0) + 1


def _end_of_closing_marks(s, start, open_quotes):
    """
    Return the index after the closing brackets and quote marks that start at ``start``.

    A quote mark closes a quotation only when one is open for it, wherever the quotation
    began: in ``He said:" Go now!" Then left.`` the first quote mark opens the quotation, and
    the second closes it. The quotations that these marks close are closed in ``open_quotes``.
    """
    end = start
    while end < len(s):
        char = s[end]
        if char in _CLOSING_BRACKETS:
            end += 1
            continue
        if (
            char in _SPACES_BEFORE_GUILLEMET
            and s[end + 1 : end + 2] == "»"
            and open_quotes.get("«", 0)
        ):
            # French sets a space before the closing guillemet: « Pas de panique. »
            end += 1
            continue
        opener = _QUOTE_OPENERS.get(char)
        if opener is None or not open_quotes.get(opener, 0):
            break
        open_quotes[opener] -= 1
        end += 1
    return end


def split_string_by_punctuations(s, *, split_thai_and_lao_sentences=True):
    result = []
    txt = ""
    if split_thai_and_lao_sentences:
        # A space that ends a Thai or Lao sentence ends the line like a line break.
        s = _THAI_OR_LAO_SENTENCE_SPACE.sub("\n", s)

    previous_char = ""
    next_char = ""
    skip_until = 0
    # The quotations still open, so that a quote mark closes the quotation that a comma or a
    # stop split into several lines. A line break ends them.
    open_quotes = {}
    list_number_marks = {match.end() - 1 for match in _LIST_ITEM_NUMBER.finditer(s)}
    indic_dots = _find_indic_dots(s)
    initial_dots = _find_initial_dots(s)
    ordinal_dots = _find_ordinal_dots(s)
    portuguese_or_spanish_dots = _find_portuguese_or_spanish_dots(s)
    russian_dots = _find_russian_dots(s)
    leading_decimal_dots = {match.end() - 1 for match in _LEADING_DECIMAL_DOT.finditer(s)}
    leading_name_dots = {match.end() - 1 for match in _LEADING_NAME_DOT.finditer(s)}
    for i in range(len(s)):
        if i < skip_until:
            continue
        char = s[i]
        if char == "\n":
            result.append(txt.strip())
            txt = ""
            open_quotes.clear()
            continue

        if i > 0:
            previous_char = s[i - 1]
        if i < len(s) - 1:
            next_char = s[i + 1]

        if char == "." and previous_char.isdigit() and next_char.isdigit():
            # # In the case of "withdraw 10,000, charged at 2.5% fee", the dot in "2.5" should not be treated as a line break marker
            txt += char
            continue

        if (
            char == "."
            and previous_char.isalpha()
            and next_char.isalpha()
            and unicodedata.east_asian_width(previous_char) != "W"
            and unicodedata.east_asian_width(next_char) != "W"
        ):
            # Edge TTS reads "U.S.", "e.g.", "9 a.m." and "example.com" as one word each. Next to a
            # Chinese, Japanese or Korean character the dot still ends the sentence, as in "很好.我们".
            txt += char
            continue

        if (
            char == "."
            and next_char.isdigit()
            # In "रु.500" the character before the dot is a vowel sign.
            and (previous_char.isalpha() or _ABBREVIATION_BEFORE_NUMBER.search(txt))
            and unicodedata.east_asian_width(previous_char) != "W"
        ):
            # Edge TTS usually returns "No.1", "Vol.2" and "Fig.3" as one word. After a Chinese,
            # Japanese or Korean character the dot still ends the sentence, as in "很好.2025年".
            txt += char
            continue

        if (
            char == "."
            and next_char.isascii()
            and next_char.islower()
            and _NAME_WITH_DIGIT.search(txt)
        ):
            # "Web3.js" is one name like "Vue.js": a line break there showed "js" on the next line.
            txt += char
            continue

        if i in list_number_marks:
            # "1. Drink water" stays in one line: a line break there showed "1" alone as a
            # subtitle for a fraction of a second.
            txt += char
            continue

        if i in indic_dots:
            # "बी.जे.पी. ने" and "डॉ. शर्मा" stay in one line: a line break at each dot showed "बी",
            # "जे", "पी" and "डॉ" alone as subtitles for a fraction of a second.
            txt += char
            continue

        if i in initial_dots:
            # "J. K. Rowling" stays in one line: a line break after each initial showed "J" and
            # "K" alone as subtitles for a fraction of a second.
            txt += char
            continue

        if i in ordinal_dots:
            # "Osmanlı 19. yüzyılda değişti" stays in one line: a line break at the dot showed
            # "Osmanlı 19" and "yüzyılda değişti" as two subtitles.
            txt += char
            continue

        if i in portuguese_or_spanish_dots:
            # "O Sr. Silva" and "p. ex. banana" stay in one line: a line break at the dot showed
            # "O Sr", "p" and "ex" alone as subtitles for a fraction of a second.
            txt += char
            continue

        if i in russian_dots:
            # "т. е. воду" stays in one line: a line break at each dot showed "т" and "е" alone as
            # subtitles.
            txt += char
            continue

        if i in leading_decimal_dots:
            # Edge TTS reads ".5" and "$.99" as one word each. A line break at the dot showed
            # "It weighs .5 kg" as "It weighs" and "5 kg".
            txt += char
            continue

        if i in leading_name_dots:
            # Edge TTS reads ".NET" as one word. A line break at the dot showed
            # "We use C# and .NET" as "We use C# and" and "NET".
            txt += char
            continue

        # Scripts copied from formatted text can use non-breaking spaces.
        spacing = _ABBREVIATION_SPACE.match(s, i + 1) if char == "." else None
        if spacing and (
            _TITLE_BEFORE_NAME.search(txt) or _RUSSIAN_PLACE_BEFORE_NAME.search(txt)
        ):
            # "Dr. Smith" and "Mt. Everest" stay in one line: the dot of a title before a name
            # ends no sentence, and a line break there showed "Dr" or "Mt" alone as a subtitle.
            txt += char
            continue

        if spacing and _ABBREVIATION_INSIDE_SENTENCE.search(txt):
            # Edge TTS reads "vs.", "e.g." and "i.e." with no pause after them. A line break there
            # showed "e.g" alone as a subtitle for a fraction of a second.
            txt += char
            continue

        if (
            spacing
            and s[spacing.end() : spacing.end() + 1].isdigit()
            and _ABBREVIATION_BEFORE_NUMBER.search(txt)
        ):
            # "No. 1", "Fig. 3" and "Jan. 5" stay in one line: a line break
            # there showed "No", "Fig" or "Jan" alone as a subtitle.
            txt += char
            continue

        if (
            spacing
            and s[spacing.end() : spacing.end() + 1].islower()
            and _ABBREVIATION_BEFORE_LOWERCASE.search(txt)
        ):
            # "The U.S. economy grew" and "9 a.m. sharp" stay in one line: a lowercase
            # word after the abbreviation means the sentence has not ended, and a line
            # break there showed "The U.S" alone as a subtitle.
            txt += char
            continue

        if (
            char == "."
            and _ABBREVIATION_SUFFIX.match(s, i + 1)
            and _ABBREVIATION_BEFORE_LOWERCASE.search(txt)
        ):
            # A line break in "The U.S.-based company" showed "The U.S" and "-based company". The
            # mark after the stop is added here too: an apostrophe there opens no quotation.
            txt += s[i : i + 2]
            skip_until = i + 2
            continue

        if char in (":", "：") and previous_char.isdigit() and next_char.isdigit():
            # Edge TTS returns a clock time such as "10:30" or "10：30" as one word, so it is no line break.
            txt += char
            continue

        if char in (",", "，", "、") and previous_char.isdigit() and next_char.isdigit():
            # 数字中间的逗号和顿号不是断句符，例如 "1,000 years"、"1，299元"、"第1、2名"。
            # Edge TTS 的 word boundary 通常会把这种数字整体作为连续内容返回；
            # 如果这里拆成 "1" 和 "000 years"，后续字幕聚合会无法匹配脚本原文，
            # 整段字幕都不会生成。
            txt += char
            continue

        if char not in const.PUNCTUATIONS:
            txt += char
            if char in _TRACKED_QUOTE_MARKS:
                _track_quote(open_quotes, s, i)
        else:
            # A quotation or bracket that closes right after the full stop, as in
            # `"Hello." She left` and `(He left.) Then`, stays on the line it closes. The
            # line keeps its stop, so that it stays a part of the script, in order. The
            # whole run of stops is read once: the marks after its first stop add nothing.
            run_end = i + 1
            while run_end < len(s) and s[run_end] in _SINGLE_CHARACTER_PUNCTUATIONS:
                run_end += 1
            closing_end = _end_of_closing_marks(s, run_end, open_quotes)
            if closing_end > run_end:
                txt += s[i:closing_end]
            result.append(txt.strip())
            txt = ""
            skip_until = closing_end
    result.append(txt.strip())
    # filter empty string
    result = list(filter(None, result))
    return result


def split_comma_separated_terms(text: str) -> list[str]:
    terms = [term.strip() for term in re.split(r"[,，]", text)]
    return [term for term in terms if term]


def contains_han(text: str) -> bool:
    return bool(
        re.search(
            r"[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff"
            r"\U00020000-\U0002fa1f\U00030000-\U000323af]",
            text,
        )
    )


def has_only_latin_letters(text: str) -> bool:
    """至少含一个拉丁字母，且没有其他文字的字母。"""
    letters = [char for char in unicodedata.normalize("NFKC", text) if char.isalpha()]
    return bool(letters) and all(
        unicodedata.name(char, "").startswith("LATIN ") for char in letters
    )


PAUSE_TAG_KEYWORDS = (
    r"pause|pausa|silence|silencio|silêncio|silenzio|stille|"
    r"пауза|тишина|停顿|暂停|静音|ポーズ|一時停止|無音|일시중지|정지"
)
# 匹配所有包含停顿关键词的标签（方括号或圆括号），无论其参数合法与否均匹配，
# 以确保非法标签（如 [pause: -2s]、[pause: nope]、[pause: 0s]）在合成前被彻底清除而不会泄漏给 TTS。
# 中文输入法会把括号打成全角（）、［］或【】；只认半角时，`（停顿：2秒）` 会被原样朗读。
# 关键词后不能用 `\b`：中日韩文字和数字都属于 `\w`，`[停顿3秒]` 这种不写冒号的
# 常见写法会因为没有词边界而漏匹配，标签原文被直接朗读。这里只禁止关键词后
# 紧跟字母（允许数字），`[paused]`、`[暂停一下]` 这类普通文字仍不会被误判。
PAUSE_TAG_PATTERN = re.compile(
    rf"[\[\(（［【]\s*(?:{PAUSE_TAG_KEYWORDS})(?![^\W\d])"
    rf"(?:\s*[:：]?\s*([^\]\)）］】]*?))?\s*[\]\)）］】]",
    re.IGNORECASE,
)

# The word for seconds in the other languages that have a pause keyword above: Spanish and
# Portuguese, Catalan, Italian, French, German, Russian and Korean.
_LOCAL_SECOND_UNITS = (
    r"segundos?|segons?|second[oi]|secondes?|sek|sekunden?|сек|секунд[аыу]?|с|초"
)

# Fold only fullwidth ASCII in the argument. NFKC would also turn ① and ² into digits.
_PAUSE_ARGUMENT_WIDTH = {code: code - 0xFEE0 for code in range(0xFF01, 0xFF5F)}

# 停顿时长安全阈值（单位：秒）：
# 最小有效停顿为 0.1 秒（100ms），小于此值的请求会被校验并修正为 0.1s；
# 小于等于 0 秒或非法非数字的停顿标签会被判定为无效标签并直接移除，不朗读也不生成静音；
# 最大停顿上限为 10.0 秒，超过部分会被安全截断。
MIN_PAUSE_DURATION_SECONDS = 0.1
MAX_PAUSE_DURATION_SECONDS = 10.0


def has_pause_tags(text: str) -> bool:
    """检查文本中是否包含停顿/暂停标签。"""
    if not text:
        return False
    return bool(PAUSE_TAG_PATTERN.search(text))


def remove_pause_tags(text: str) -> str:
    """
    移除脚本文本中的所有停顿/暂停标签（包括有效与无效标签）。

    在字幕分句、LLM关键词提取或作为发音文本传递给 TTS 时，必须将此类非发音标记清除，
    避免非法或未处理的标签被朗读或作为视觉搜索词。
    """
    if not text:
        return ""
    cleaned = PAUSE_TAG_PATTERN.sub(" ", text)
    # 合并连续水平空格，保留换行
    cleaned = re.sub(r"[ \t]+", " ", cleaned)
    return cleaned.strip()


# Marks that Edge TTS returns no audio for when they are the whole request, checked with
# an English and a Chinese voice. It does speak others: "&" is read as "and" / "和".
_SILENT_MARKS = frozenset(
    ".,!?;:\"'()[]{}-~|"
    "。，！？；：、…·•–—"
    "“”‘’«»（）【】《》「」『』"
)


def _append_speech_segment(segments: list[tuple[str, Any]], text: str) -> None:
    """
    Add the text between two pause tags, unless it only has marks TTS is silent for.

    Such text is left over next to a tag, as in "Thanks [pause: 2s]." or
    "\"Go home [pause: 1s]\"", or is a separator line such as "---". A request for
    it alone returns no audio, which fails the whole narration.
    """
    text = text.strip()
    if any(char not in _SILENT_MARKS and not char.isspace() for char in text):
        segments.append(("speech", text))


def parse_script_with_pauses(text: str) -> list[tuple[str, Any]]:
    """
    解析脚本中的文本与停顿标签。

    连续停顿标签会自动合并为一个停顿段；
    非法标签（如非数字参数、小于等于 0 的时长）会被直接移除并忽略，绝不会作为台词传给 TTS；
    小于 MIN_PAUSE_DURATION_SECONDS (0.1s/100ms) 的过小停顿会被校验并提升至 0.1s；
    超过 MAX_PAUSE_DURATION_SECONDS (10.0s) 的过长停顿会被限制在安全上限内。

    Returns:
        有序元组列表，形式为 [("speech", "文案"), ("pause", 2.0), ...]
    """
    if not text:
        return []

    segments: list[tuple[str, Any]] = []
    last_idx = 0

    for match in PAUSE_TAG_PATTERN.finditer(text):
        start, end = match.span()
        if start > last_idx:
            _append_speech_segment(segments, text[last_idx:start])

        raw_arg = match.group(1)
        if raw_arg is None or not raw_arg.strip():
            # 未指定参数时，默认停顿 1.0 秒
            duration = 1.0
        else:
            raw_arg_str = raw_arg.strip()
            num_match = re.match(
                # A decimal comma, as in "0,5s", has one or two digits after it: "1,000 ms" is no decimal.
                r"^([+-]?(?:\d+(?:\.\d+|,\d{1,2})?|\.\d+))"
                rf"\s*(?:s|sec|secs|second|seconds|秒|{_LOCAL_SECOND_UNITS}|"
                r"(?P<milliseconds>ms|msecs?|millis|milliseconds?|毫秒|ミリ秒|밀리초))?$",
                raw_arg_str.translate(_PAUSE_ARGUMENT_WIDTH),
                re.IGNORECASE,
            )
            if not num_match:
                logger.warning(
                    f"invalid pause tag value '{raw_arg_str}', tag removed and ignored"
                )
                last_idx = end
                continue

            val = float(num_match.group(1).replace(",", "."))
            duration = val / 1000.0 if num_match.group("milliseconds") else val

        if duration <= 0:
            logger.warning(
                f"invalid non-positive pause duration {duration}s, tag removed and ignored"
            )
            last_idx = end
            continue

        if duration < MIN_PAUSE_DURATION_SECONDS:
            logger.warning(
                f"pause duration {duration:.3f}s is below minimum limit of {MIN_PAUSE_DURATION_SECONDS}s (100ms), "
                f"clamped to {MIN_PAUSE_DURATION_SECONDS}s"
            )
            duration = MIN_PAUSE_DURATION_SECONDS

        if duration > MAX_PAUSE_DURATION_SECONDS:
            logger.warning(
                f"pause duration {duration}s exceeds maximum limit of {MAX_PAUSE_DURATION_SECONDS}s, "
                f"clamped to {MAX_PAUSE_DURATION_SECONDS}s"
            )
            duration = MAX_PAUSE_DURATION_SECONDS

        # 连续出现的停顿标签合并为一个停顿段，避免生成碎片化静音文件
        if segments and segments[-1][0] == "pause":
            merged_duration = min(
                segments[-1][1] + duration, MAX_PAUSE_DURATION_SECONDS
            )
            segments[-1] = ("pause", merged_duration)
        else:
            segments.append(("pause", duration))

        last_idx = end

    if last_idx < len(text):
        _append_speech_segment(segments, text[last_idx:])

    return segments


# Emoji are pictures, not words: Edge TTS reads their names aloud ("chart
# increasing") and the subtitle fonts draw them as boxes. These are the code
# points drawn as emoji even without U+FE0F (Emoji_Presentation in Unicode's
# emoji-data.txt), with whole pictograph blocks so that new emoji are covered.
_EMOJI_CHARACTERS = (
    r"\U0001F1E6-\U0001F1FF"  # regional indicators: two of them make a flag
    r"\U0001F300-\U0001F64F"  # pictographs, skin tones and smileys
    r"\U0001F680-\U0001F6FF\U0001F7E0-\U0001F7EB\U0001F7F0"
    r"\U0001F900-\U0001F9FF\U0001FA70-\U0001FAFF"
    r"\U0001F004\U0001F0CF\U0001F18E\U0001F191-\U0001F19A\U0001F201\U0001F21A"
    r"\U0001F22F\U0001F232-\U0001F236\U0001F238-\U0001F23A\U0001F250\U0001F251"
    r"\u231A\u231B\u23E9-\u23EC\u23F0\u23F3\u25FD\u25FE\u2614\u2615\u2648-\u2653"
    r"\u267F\u2693\u26A1\u26AA\u26AB\u26BD\u26BE\u26C4\u26C5\u26CE\u26D4\u26EA"
    r"\u26F2\u26F3\u26F5\u26FA\u26FD\u2705\u270A\u270B\u2728\u274C\u274E"
    r"\u2753-\u2755\u2757\u2795-\u2797\u27B0\u27BF\u2B1B\u2B1C\u2B50\u2B55"
)
# One emoji: an emoji character, a symbol followed by the emoji variation
# selector U+FE0F (a heart or an arrow drawn as emoji; Unicode counts the
# information sign U+2139 as a letter), or a symbol such as a hand sign joined
# to a skin tone or to another emoji. Then come its skin tone, selectors, flag
# tags and zero-width-joined parts. A digit, # or * followed by U+FE0F is plain
# text or a keycap, and a keycap keeps its digit: "1" + U+FE0F + U+20E3 is "1".
_EMOJI = (
    rf"(?:[{_EMOJI_CHARACTERS}]|(?:[^\w\s#*]|\u2139)\uFE0F"
    rf"|[\u2600-\u27BF](?=[\u200D\U0001F3FB-\U0001F3FF]))"
    rf"(?:[{_EMOJI_CHARACTERS}\uFE0E\uFE0F\U000E0020-\U000E007F]|\u200D[^\w\s]\uFE0F?)*"
)
# A row of emoji, spaces between them included, and the space or tab on each
# side of it.
_EMOJI_PATTERN = re.compile(rf"([ \t]?)(?:{_EMOJI})+(?:[ \t]+(?:{_EMOJI})+)*([ \t]?)")
_EMOJI_KEYCAP_PATTERN = re.compile(r"([0-9#*])\uFE0F?\u20E3")
# No space is left after an opening mark or before a closing mark.
_OPENING_MARKS = "([{«¡¿（「『【《"
_CLOSING_MARKS = ".,!?;:)]}”’»…，。！？；：、）」』】》"
# Straight quotes open and close a quotation, and so do “ and ‘: they close a
# German one, which opens with „ or ‚ („So gut“), and open an English one.
_QUOTE_MARKS = "\"'„“‚‘"
# A quote mark or a line break. An apostrophe in a word, as in don't, is not a
# quote mark.
_QUOTE_MARK_PATTERN = re.compile(r"[\n\"„“‚‘]|(?<!\w)'(?!(?i:s|t|m|d|ll|re|ve)\b)|'(?!\w)")
_CLOSING_QUOTE = {'"': '"', "'": "'", "„": "“", "‚": "‘"}
# Chinese and Japanese characters: these languages put no spaces between words.
_CHINESE_OR_JAPANESE = re.compile(
    r"[\u2E80-\u312F\u3190-\u9FFF\uF900-\uFAFF\uFF00-\uFFEF\U00020000-\U0003FFFF]"
)


def _replace_keycap(match: re.Match) -> str:
    # A keycap keeps its digit, and a letter or digit right after it stays
    # apart: three keycaps in a row become "3 2 1", not "321".
    following = match.string[match.end() : match.end() + 1]
    if following.isalnum() and not _CHINESE_OR_JAPANESE.match(following):
        return match.group(1) + " "
    return match.group(1)


def _find_opening_quotes(text: str) -> set[int]:
    # The positions of the quote marks that open a quotation, pairing the quotes
    # of each line from its start.
    opening = set()
    awaited = set()  # the marks that close the quotations still open
    for match in _QUOTE_MARK_PATTERN.finditer(text):
        mark, index = match.group(), match.start()
        if mark == "\n":
            awaited.clear()
        elif mark in awaited:
            awaited.remove(mark)
        elif mark == "'" and text[index - 1 : index].isalnum():
            continue  # an apostrophe after a word: "the dogs' toys"
        else:
            opening.add(index)
            if mark in _CLOSING_QUOTE:
                awaited.add(_CLOSING_QUOTE[mark])
    return opening


def _replace_emoji(match: re.Match, opening_quotes: set[int]) -> str:
    # The words on each side of an emoji stay apart: "Let's go 👉 now",
    # "Big news 🚀Launching" and "I love🍕pizza" keep one space where the emoji
    # was. No space is left at the start or end of a line, after an opening
    # mark or before a closing mark ("Ready to grow 📈?" becomes "Ready to
    # grow?"), or between Chinese or Japanese characters. A quote mark is an
    # opening or a closing mark depending on how the quotes of its line pair up.
    text = match.string
    previous = text[match.start() - 1] if match.start() else "\n"
    following = text[match.end()] if match.end() < len(text) else "\n"
    space_before, space_after = match.groups()
    if space_before and space_after:
        return space_after
    after_opening = (
        previous.isspace()
        or previous in _OPENING_MARKS
        or match.start() - 1 in opening_quotes
    )
    before_closing = (
        following.isspace()
        or following in _CLOSING_MARKS
        or (following in _QUOTE_MARKS and match.end() not in opening_quotes)
    )
    if space_before:
        return "" if before_closing else space_before
    if space_after:
        return "" if after_opening else space_after
    if after_opening or before_closing:
        return ""
    if _CHINESE_OR_JAPANESE.search(previous + following):
        return ""
    return " "


def remove_emoji(text: str) -> str:
    """
    Remove emoji from a script before it is spoken or turned into subtitles.

    Symbols that are text by default, such as ★ ♪ → © ™, are kept.
    """
    if not text:
        return ""
    text = _EMOJI_KEYCAP_PATTERN.sub(_replace_keycap, text)
    opening_quotes = _find_opening_quotes(text)
    return _EMOJI_PATTERN.sub(lambda match: _replace_emoji(match, opening_quotes), text)


# The word that a cut splits: "Tokyo" in "Tok|yo", "don't" in "don|'t" and "$1,000"
# in "$1|,000". Chinese and Japanese text can be cut after any character. A longer
# run without spaces is not a word: Thai, for example, puts none between words.
_LETTER = rf"(?:(?!{_CHINESE_OR_JAPANESE.pattern})\S)"
_SPLIT_WORD_START = re.compile(
    rf"(?:^|(?<=\s)|(?<={_CHINESE_OR_JAPANESE.pattern})){_LETTER}{{1,30}}$"
)
_SPLIT_WORD_END = re.compile(rf"[^\w\s]?(?!{_CHINESE_OR_JAPANESE.pattern})\w")


def cut_at_word(text: str, max_length: int) -> str:
    """Cut text to max_length characters, leaving out a word that the cut would split."""
    if len(text) <= max_length:
        return text
    cut = text[:max_length]
    # A combining mark still belongs to the word even when followed by a space.
    if _SPLIT_WORD_END.match(text, max_length) or (
        cut and unicodedata.category(text[max_length]).startswith("M")
    ):
        cut = _SPLIT_WORD_START.sub("", cut).rstrip() or cut
    return cut.rstrip()


def normalize_script_for_subtitle_matching(video_script: str) -> str:
    """
    清理字幕匹配前的脚本文本。

    用户可能手动输入 Markdown 分隔符、标题强调或 `_` 这类格式符号。
    这些字符通常不会出现在 TTS/Whisper 的识别结果里；如果继续参与
    字幕逐行匹配，脚本行数量会大于真实字幕行数量，最终可能补出
    `00:00:00,000 --> 00:00:00,000`，导致剪辑软件无法导入 SRT。
    Emoji are left out as well: tts() does not speak them.
    """
    video_script = remove_emoji(remove_pause_tags(video_script or ""))
    underscore_count = video_script.count("_")
    video_script = video_script.replace("_", "")
    cleaned_lines = []
    removed_separator_lines = 0
    for line in video_script.splitlines():
        line = line.strip()
        # Markdown 分隔符或强调符号单独成行时不会被 TTS 朗读，必须从
        # 脚本行里移除，避免字幕聚合卡在这类“不可发声”的目标行上。
        # Neither is a line without a letter or digit: "* * *", "———", "• • •".
        if line and not re.sub(r"[_\W]+", "", line):
            removed_separator_lines += 1
            continue
        cleaned_lines.append(line)

    normalized_script = "\n".join(cleaned_lines).strip()
    if underscore_count or removed_separator_lines:
        logger.debug(
            "normalized script for subtitle matching, "
            f"removed underscores: {underscore_count}, "
            f"removed markdown separator lines: {removed_separator_lines}"
        )
    return normalized_script


def md5(text):
    import hashlib

    return hashlib.md5(text.encode("utf-8")).hexdigest()


def resolve_ui_language(
    saved_language: str | None,
    browser_locale: str | None,
    supported_languages: Iterable[str],
    default_language: str = "en",
) -> str:
    """
    按“已保存设置、浏览器语言、默认语言”的优先级选择界面语言。

    浏览器通常返回带地区的 locale，例如 ``zh-CN``、``pt-BR``。语言文件使用
    ``zh``、``pt`` 这类基础代码，因此先尝试完整匹配，再回退到连字符前的语言
    代码。函数保持纯逻辑，避免把浏览器上下文和配置写入耦合到工具层，便于测试。
    """
    supported = [str(language).strip() for language in supported_languages]
    supported_by_lower = {
        language.lower(): language for language in supported if language
    }

    def match_language(value: str | None) -> str | None:
        normalized = str(value or "").strip().replace("_", "-").lower()
        if not normalized:
            return None
        if normalized in supported_by_lower:
            return supported_by_lower[normalized]
        base_language = normalized.split("-", 1)[0]
        return supported_by_lower.get(base_language)

    saved_match = match_language(saved_language)
    if saved_match:
        return saved_match

    browser_match = match_language(browser_locale)
    if browser_match:
        return browser_match

    default_match = match_language(default_language)
    if default_match:
        return default_match

    # 正常项目始终包含英文；保留空语言集合兜底，避免损坏的语言目录让页面
    # 初始化直接抛异常，后续翻译函数会继续显示原始 key 以便诊断。
    return supported[0] if supported else default_language


@lru_cache(maxsize=8)
def load_locales(i18n_dir):
    # WebUI 每次交互都会触发 Streamlit 重新执行脚本，语言文件运行期不会变化，
    # 因此缓存解析结果，避免反复读取和解析所有 i18n JSON 文件。
    _locales = {}
    for root, dirs, files in os.walk(i18n_dir):
        for file in files:
            # macOS 归档在其他系统解包后可能留下 AppleDouble 元数据。
            if file.endswith(".json") and not file.startswith("._"):
                lang = file.split(".")[0]
                with open(os.path.join(root, file), "r", encoding="utf-8-sig") as f:
                    _locales[lang] = json.loads(f.read())
    return _locales


def parse_extension(filename):
    return Path(filename).suffix.lower().lstrip('.')
