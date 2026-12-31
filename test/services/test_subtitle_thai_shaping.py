"""Thai subtitles must keep their tone marks above the vowels.

Pillow without Raqm, as on Windows, draws the tone mark of "ที่" at the height of the
vowel below it. The two overlap, and the word reads "ที". These tests check the drawn
glyphs, like the ones for Arabic and Devanagari subtitles.
"""

from pathlib import Path
from unittest.mock import patch

import numpy as np
import pytest
from khatt.video import TextClip as ShapedTextClip
from loguru import logger
from moviepy import ColorClip, TextClip

from app.services import video as vd
from app.services.utils import subtitle_shaping

FONT_DIR = Path(__file__).resolve().parents[2] / "resource/fonts"
# The default subtitle font has no Thai letters, and the bundled Hindi font no Latin ones.
DEFAULT_FONT = str(FONT_DIR / "STHeitiMedium.ttc")
THAI_FONT = str(FONT_DIR / "Charm-Bold.ttf")
HINDI_FONT = str(FONT_DIR / "NotoSansDevanagari-Regular.ttf")
# At size 60 its first line fills the 972 px that a 1080 px wide video has for text.
LONG_THAI = "เชียงใหม่เป็นเมืองท่องเที่ยวที่มีชื่อเสียงทางภาคเหนือของประเทศไทย"

# khatt warns when it cuts off text or its outline, and when no font has a character.
pytestmark = pytest.mark.filterwarnings("error::khatt.TextOverflowWarning")
no_character_is_skipped = pytest.mark.filterwarnings(
    "error::khatt.UnsupportedCharacterWarning"
)


def drawn_pixels(text, font):
    clip = subtitle_shaping.text_clip(
        TextClip, text=text, font=font, font_size=100, color="white"
    )
    return clip.mask.get_frame(0) > 0.5


def ink_height(text, font):
    """The height of the top of the glyphs over the bottom edge of the clip."""
    pixels = drawn_pixels(text, font)
    return pixels.shape[0] - np.nonzero(pixels.any(axis=1))[0].min()


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("สวัสดีค่ะ", True),
        ("iPhone ที่ซื้อมาใหม่", True),
        ("฿99", False),
        ("๑๒๓", False),
        ("Hello world", False),
    ],
)
def test_thai_script_detection(text, expected):
    assert subtitle_shaping.needs_shaping(text) is expected


@no_character_is_skipped
@pytest.mark.parametrize(
    ("font", "before"),
    [
        (THAI_FONT, ""),
        (THAI_FONT, "iPhone "),
        (DEFAULT_FONT, ""),
        (DEFAULT_FONT, "中文 "),
        (DEFAULT_FONT, "มา 中文 AI "),
    ],
    ids=[
        "thai-font",
        "after-latin",
        "default-font",
        "after-chinese",
        "after-thai-chinese-and-latin",
    ],
)
@pytest.mark.parametrize(
    ("word", "without_mark"),
    [
        ("ที่", "ที"),
        ("ดื่ม", "ดืม"),
        ("ซื้อ", "ซือ"),
        # The circle of the vowel ำ goes between the letter and its tone mark.
        ("น้ำ", "น้"),
    ],
)
def test_tone_marks_are_drawn_above_the_vowels(word, without_mark, font, before):
    rise = ink_height(before + word, font) - ink_height(before + without_mark, font)

    # The marks are about 30 px high at this size.
    assert rise >= 25
    # A word of another script in front must not change how the Thai word is drawn.
    alone = ink_height(word, font) - ink_height(without_mark, font)
    assert abs(rise - alone) <= 1


@no_character_is_skipped
def test_accent_before_a_thai_word_stays_on_its_letter():
    # An accent that is a character of its own draws the same word as the letter "é".
    accented = drawn_pixels("Cafe\u0301 ที่นี่", THAI_FONT)
    assert np.array_equal(accented, drawn_pixels("Caf\u00e9 ที่นี่", THAI_FONT))


@pytest.mark.filterwarnings("ignore::khatt.UnsupportedCharacterWarning")
def test_hindi_after_a_latin_word_is_shaped_like_hindi_alone():
    # The font skips the Latin letters, so both draw the same Hindi words.
    alone = drawn_pixels("इतिहास क्षण", HINDI_FONT).sum()
    after_latin = drawn_pixels("iPhone इतिहास क्षण", HINDI_FONT).sum()

    assert after_latin == pytest.approx(alone, rel=0.01)


def test_font_without_thai_letters_falls_back_to_the_bundled_thai_font(tmp_path):
    unreadable = tmp_path / "unreadable.ttf"
    unreadable.write_bytes(b"not a font")
    for selected in (DEFAULT_FONT, str(unreadable)):
        font, fell_back = subtitle_shaping.resolve_font(selected, "สวัสดี")
        assert fell_back
        assert Path(font).name == "Charm-Bold.ttf"
        assert vd.subtitle_font_supports_text(selected, "สวัสดี")


def test_font_with_thai_letters_is_kept():
    selected = str(FONT_DIR / "Charm-Regular.ttf")
    assert subtitle_shaping.resolve_font(selected, "สวัสดี") == (selected, False)


def test_selected_font_is_kept_without_the_bundled_thai_font(monkeypatch):
    monkeypatch.setattr(subtitle_shaping, "_THAI_FALLBACK_FONT_NAME", "missing.ttf")
    assert subtitle_shaping.resolve_font(DEFAULT_FONT, "สวัสดี") == (DEFAULT_FONT, False)
    assert not vd.subtitle_font_supports_text(DEFAULT_FONT, "สวัสดี")


def test_long_thai_text_wraps_by_its_shaped_width():
    for max_width in range(240, 973, 61):
        wrapped, _ = vd.wrap_text(LONG_THAI, max_width, font=THAI_FONT, fontsize=60)
        lines = wrapped.split("\n")
        assert "".join(lines) == LONG_THAI
        assert all(
            subtitle_shaping.text_width(line, THAI_FONT, 60) <= max_width for line in lines
        )


def test_closing_mark_does_not_start_a_thai_line():
    text = "สวัสดีครับ"
    max_width = subtitle_shaping.text_width(text, THAI_FONT, 60)

    wrapped, _ = vd.wrap_text(text + "”", max_width, font=THAI_FONT, fontsize=60)

    assert wrapped.split("\n") == ["สวัสดีครั", "บ”"]


@pytest.mark.parametrize(
    ("text", "expected"),
    [("มาทำ", "มา\nทำ"), ("ดื่มน้ำ", "ดื่ม\nน้ำ"), ("ดื่มน้ำ”", "ดื่ม\nน้ำ”")],
)
def test_wrapping_keeps_sara_am_with_the_consonant(text, expected):
    # Force a break before the vowel or the closing quote.
    max_width = subtitle_shaping.text_width(text[:-1], THAI_FONT, 60)
    wrapped, _ = vd.wrap_text(text, max_width, font=THAI_FONT, fontsize=60)
    assert wrapped == expected


class _FakeAudio:
    duration = 3

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        self.close()

    def close(self):
        pass

    def with_effects(self, _effects):
        return self


@no_character_is_skipped
@pytest.mark.parametrize(
    "style",
    [
        {},
        {"text_background_color": "#000000"},
        {"text_background_color": "#000000", "rounded_subtitle_background": True},
    ],
    ids=["no-background", "background", "rounded-background"],
)
def test_thai_cues_render_next_to_other_scripts(style, tmp_path):
    expected_fonts = {
        LONG_THAI: "Charm-Bold.ttf",
        "ที่นี่ 中文测试": "Charm-Bold.ttf",
        "ที่นี่ مرحبا": "NotoNaskhArabic-Regular.ttf",
        "مرحبا بالعالم": "NotoNaskhArabic-Regular.ttf",
        "इतिहास में": "NotoSansDevanagari-Regular.ttf",
        "Hello world": None,
    }
    subtitle_path = tmp_path / "subtitle.srt"
    subtitle_path.write_text(
        "".join(
            f"{index + 1}\n00:00:0{index},000 --> 00:00:0{index + 1},000\n{text}\n\n"
            for index, text in enumerate(expected_fonts)
        ),
        encoding="utf-8",
    )
    params = vd.VideoParams(
        video_subject="test",
        font_name="STHeitiMedium.ttc",
        font_size=60,
        stroke_width=2,
        bgm_type="",
        **style,
    )
    source = ColorClip((1080, 1920), color=(20, 30, 60), duration=len(expected_fonts))
    frames = []

    def write(clip, *_args, **_kwargs):
        frames.extend(clip.get_frame(index + 0.5) for index in range(len(expected_fonts)))

    messages = []
    sink = logger.add(lambda message: messages.append(str(message)), level="WARNING")
    try:
        with (
            patch.object(vd, "_open_video_clip_quietly", return_value=source),
            patch.object(vd, "AudioFileClip", return_value=_FakeAudio()),
            patch.object(vd, "_write_videofile_with_codec_fallback", side_effect=write),
            patch.object(vd.utils, "font_dir", return_value=str(FONT_DIR)),
            patch.object(
                subtitle_shaping, "ShapedTextClip", wraps=ShapedTextClip
            ) as khatt_renderer,
        ):
            vd.generate_video(
                video_path="combined.mp4",
                audio_path="voice.mp3",
                subtitle_path=str(subtitle_path),
                output_file=str(tmp_path / "final.mp4"),
                params=params,
            )
    finally:
        logger.remove(sink)

    # The subtitle clips have a color, unlike the clips that only measure a subtitle.
    fonts = [
        Path(call.kwargs["font"]).name
        for call in khatt_renderer.call_args_list
        if "color" in call.kwargs
    ]
    assert fonts == [name for name in expected_fonts.values() if name]
    assert all((frame >= 250).all(axis=2).any() for frame in frames)
    assert sum("for Thai subtitles" in message for message in messages) == 1
