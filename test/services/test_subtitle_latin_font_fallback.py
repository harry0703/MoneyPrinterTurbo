"""所选字体缺少字母（如越南语、罗马尼亚语、哈萨克语）时，字幕改用能画全的自带字体。"""

import shutil
import subprocess
import tomllib
import unicodedata
from pathlib import Path
from unittest.mock import patch

import numpy as np
import pytest
from moviepy import TextClip
from PIL import ImageFont

from app.models.schema import VideoAspect, VideoParams
from app.services import video

FONT_DIR = Path(__file__).resolve().parents[2] / "resource/fonts"
DEFAULT_FONT = "STHeitiMedium.ttc"
FALLBACK_FONT = "BeVietnamPro-Bold.ttf"
SECOND_FALLBACK_FONT = "Charm-Regular.ttf"
CYRILLIC_FALLBACK_FONT = "Rubik-Bold.ttf"
VIETNAMESE = "Trí tuệ nhân tạo đang thay đổi cuộc sống"
ROMANIAN = "Știința și viața"
KAZAKH = "Қазақстан — үлкен әрі әдемі ел, ғылым мен өнер"
MISSING_GLYPH = "\U0010ffff"


@pytest.fixture(params=["pillow-default", "without-raqm"])
def text_layout(request, monkeypatch):
    """分别用 Pillow 自己选的排版方式和基本排版运行；系统没有 FriBiDi 时 Pillow 只有后者。"""
    if request.param == "without-raqm":
        monkeypatch.setattr(ImageFont.core, "HAVE_RAQM", False)
    video._subtitle_font_supports_sample.cache_clear()
    yield
    video._subtitle_font_supports_sample.cache_clear()


def _romanian_font():
    # Be Vietnam Pro 的 Ș ș Ț ț 要靠 Raqm 组合，没有 Raqm 时画不出来。
    return FALLBACK_FONT if ImageFont.core.HAVE_RAQM else SECOND_FALLBACK_FONT


def _picture(font, text):
    clip = TextClip(font=str(font), text=text, font_size=32, color="white", size=(1200, 90))
    return clip.mask.get_frame(0)


def _undrawn_letters(font, text):
    """返回画出来是方框、空白或丢了附加符号的字符，只看像素，不看字体名。"""
    drawn = _picture(font, text)
    return {
        char
        for char in set(text) - {" "}
        for stand_in in {MISSING_GLYPH, unicodedata.normalize("NFD", char)[0]} - {char}
        if np.array_equal(drawn, _picture(font, text.replace(char, stand_in)))
    }


def _drawn_fonts(tmp_path, monkeypatch, subtitles, font_name=DEFAULT_FONT, **style):
    """渲染一条真实短视频，返回交给 MoviePy 绘制的每条字幕及其字体。"""
    monkeypatch.setattr(VideoAspect, "to_resolution", lambda self: (320, 180))
    footage, voice, srt, output = (
        tmp_path / name for name in ("blue.mp4", "voice.wav", "captions.srt", "out.mp4")
    )
    seconds = len(subtitles)
    subprocess.run([
        "ffmpeg", "-nostdin", "-v", "error", "-f", "lavfi", "-i",
        f"color=blue:s=320x180:r=10:d={seconds}", "-f", "lavfi", "-i", f"sine=d={seconds}",
        "-map", "0:v", "-c:v", "libx264", str(footage), "-map", "1:a", str(voice),
    ], check=True)
    srt.write_text(
        "".join(
            f"{i}\n00:00:0{i - 1},000 --> 00:00:0{i},000\n{text}\n\n"
            for i, text in enumerate(subtitles, start=1)
        ),
        encoding="utf-8",
    )
    params = VideoParams(
        video_subject="caption", subtitle_enabled=True, font_name=font_name,
        font_size=16, stroke_width=1, bgm_type="", **style,
    )
    with patch.object(video, "TextClip", wraps=TextClip) as renderer:
        video.generate_video(str(footage), str(voice), str(srt), str(output), params)
    assert output.stat().st_size
    return [
        (call.kwargs["text"].replace("\n", " "), Path(call.kwargs["font"]).name)
        for call in renderer.call_args_list
        if "color" in call.kwargs
    ]


needs_ffmpeg = pytest.mark.skipif(not shutil.which("ffmpeg"), reason="native FFmpeg required")


@needs_ffmpeg
@pytest.mark.parametrize("font_name", [DEFAULT_FONT, "MicrosoftYaHeiBold.ttc"])
@pytest.mark.parametrize(
    "text",
    [VIETNAMESE, unicodedata.normalize("NFD", VIETNAMESE), ROMANIAN, KAZAKH],
    ids=["vietnamese", "vietnamese-decomposed", "romanian", "kazakh"],
)
def test_letters_missing_from_the_font_use_the_bundled_one(
    tmp_path, monkeypatch, text_layout, font_name, text
):
    # 同一条视频只用一种字体，没有缺字的字幕也一起换。
    fonts = {ROMANIAN: _romanian_font(), KAZAKH: CYRILLIC_FALLBACK_FONT}
    expected = fonts.get(text, FALLBACK_FONT)
    assert _drawn_fonts(tmp_path, monkeypatch, ["Hello", text], font_name) == [
        ("Hello", expected),
        (text, expected),
    ]


@pytest.mark.parametrize("font_name", [DEFAULT_FONT, "MicrosoftYaHeiBold.ttc"])
@pytest.mark.parametrize(
    "text",
    [
        "Ș ș Ț ț",
        ROMANIAN,
        "ÎN ȚARĂ CÂND ȘTIINȚA crește viața",
        VIETNAMESE,
        f"{ROMANIAN} {VIETNAMESE}",
        "Қазақ тілі: Ә ә Ғ ғ Қ қ Ң ң Ө ө Ұ ұ Ү ү Һ һ",
        "Өнөөдөр үүлэрхэг",
        "Пʼять років",
    ],
    ids=[
        "romanian-letters", "romanian", "romanian-capitals",
        "vietnamese", "romanian-and-vietnamese",
        "kazakh", "mongolian", "ukrainian-apostrophe",
    ],
)
def test_every_letter_is_really_drawn(text_layout, font_name, text):
    selected = str(FONT_DIR / font_name)
    assert _undrawn_letters(selected, text)
    assert _undrawn_letters(video._video_subtitle_font(selected, [text]), text) == set()


@pytest.mark.parametrize("text", [ROMANIAN, VIETNAMESE], ids=["romanian", "vietnamese"])
def test_decomposed_letters_are_drawn_with_the_same_font(text_layout, text):
    selected = str(FONT_DIR / DEFAULT_FONT)
    decomposed = unicodedata.normalize("NFD", text)
    font = video._video_subtitle_font(selected, [decomposed])
    assert font == video._video_subtitle_font(selected, [text]) != selected
    assert _undrawn_letters(font, decomposed) == set()
    if ImageFont.core.HAVE_RAQM:
        # 只有 Raqm 会把附加符号组合到字母上；基本排版逐个画出，位置可能偏移。
        assert np.array_equal(_picture(font, decomposed), _picture(font, text))


def test_second_bundled_font_is_used_only_when_the_first_cannot_draw_everything(text_layout):
    def chosen(selected, *subtitles):
        return Path(video._video_subtitle_font(str(FONT_DIR / selected), subtitles)).name

    assert chosen(DEFAULT_FONT, "Hello", ROMANIAN) == _romanian_font()
    assert chosen(DEFAULT_FONT, VIETNAMESE) == FALLBACK_FONT
    assert chosen(DEFAULT_FONT, VIETNAMESE, ROMANIAN) == _romanian_font()
    # 所选字体自己能画全，或哪个自带字体都画不全时，仍用所选字体。
    assert chosen("Charm-Bold.ttf", ROMANIAN) == "Charm-Bold.ttf"
    assert chosen(DEFAULT_FONT, ROMANIAN, "你好世界") == DEFAULT_FONT
    # 泰文字幕由 khatt 绘制，其中的泰文数字不影响其他字幕的字体。
    assert chosen(DEFAULT_FONT, "Hello", "ปี ๒๕๖๙") == DEFAULT_FONT
    assert chosen(DEFAULT_FONT, VIETNAMESE, "ปี ๒๕๖๙") == FALLBACK_FONT


def test_cyrillic_font_is_used_only_for_letters_the_selected_font_lacks(text_layout):
    def chosen(selected, *subtitles):
        return Path(video._video_subtitle_font(str(FONT_DIR / selected), subtitles)).name

    assert chosen(DEFAULT_FONT, "Привет", KAZAKH) == CYRILLIC_FALLBACK_FONT
    assert chosen("MicrosoftYaHeiBold.ttc", "Тя взе чантата ѝ") == CYRILLIC_FALLBACK_FONT
    assert chosen(FALLBACK_FONT, "Привет") == CYRILLIC_FALLBACK_FONT
    assert chosen(DEFAULT_FONT, "Съешь ещё булок", "Її ґанок", "Ђак и љубав") == DEFAULT_FONT
    assert chosen(DEFAULT_FONT, KAZAKH, "你好世界") == DEFAULT_FONT
    # Rubik has Arabic digits, but khatt draws the cues that have them.
    assert chosen(DEFAULT_FONT, "Hello", "مرحبا ٢٠٣٠") == DEFAULT_FONT
    assert chosen(DEFAULT_FONT, KAZAKH, "साल २०३०") == CYRILLIC_FALLBACK_FONT
    # Digits the selected font does have must not hide the letters it lacks.
    assert chosen("Charm-Bold.ttf", "ปี ๒๕๖๙", "5 µm") == FALLBACK_FONT


def test_fallback_fonts_are_packaged():
    with (FONT_DIR.parents[1] / "pyproject.toml").open("rb") as pyproject:
        targets = tomllib.load(pyproject)["tool"]["hatch"]["build"]["targets"]
    for name in (*video._FALLBACK_FONT_NAMES, "Rubik-OFL.txt"):
        assert (FONT_DIR / name).is_file()
        assert (
            targets["wheel"]["force-include"][f"resource/fonts/{name}"]
            == f"app/_assets/resource/fonts/{name}"
        )
        assert f"/resource/fonts/{name}" in targets["sdist"]["include"]


def test_missing_bundled_font_files_are_skipped(tmp_path, monkeypatch):
    monkeypatch.setattr(video.utils, "font_dir", lambda: str(tmp_path))
    selected = str(FONT_DIR / DEFAULT_FONT)
    assert video._video_subtitle_font(selected, [ROMANIAN]) == selected
    shutil.copy(FONT_DIR / SECOND_FALLBACK_FONT, tmp_path)
    assert video._video_subtitle_font(selected, [ROMANIAN]) == str(tmp_path / SECOND_FALLBACK_FONT)


@needs_ffmpeg
def test_rounded_background_is_measured_with_the_bundled_font(tmp_path, monkeypatch):
    measured = []
    truetype = video.ImageFont.truetype

    def spy(font, size=10, *args, **kwargs):
        if size == 16:
            measured.append(Path(font).name)
        return truetype(font, size, *args, **kwargs)

    monkeypatch.setattr(video.ImageFont, "truetype", spy)
    _drawn_fonts(
        tmp_path, monkeypatch, [VIETNAMESE],
        text_background_color="#000000", rounded_subtitle_background=True,
    )
    assert set(measured) == {FALLBACK_FONT}


@needs_ffmpeg
@pytest.mark.parametrize(
    "subtitles",
    [["Hello world"], ["你好世界"], ["Привет"], [VIETNAMESE, "你好世界"]],
    ids=["english", "chinese", "russian", "vietnamese-and-chinese"],
)
def test_selected_font_is_kept_when_the_bundled_one_is_no_better(tmp_path, monkeypatch, subtitles):
    drawn = _drawn_fonts(tmp_path, monkeypatch, subtitles)
    assert drawn == [(text, DEFAULT_FONT) for text in subtitles]


def test_letters_drawn_by_khatt_do_not_change_the_font():
    font = str(FONT_DIR / DEFAULT_FONT)
    assert video._video_subtitle_font(font, ["مرحبا بالعالم", "สวัสดี", "안녕하세요"]) == font
    assert video._video_subtitle_font(font, []) == font
    assert Path(video._video_subtitle_font(font, ["สวัสดี", VIETNAMESE])).name == FALLBACK_FONT
