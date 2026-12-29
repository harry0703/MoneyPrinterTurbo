"""Korean subtitles must be readable with every bundled font.

The other bundled fonts have no Korean letters, so they were drawn as boxes. These tests
check the drawn glyphs, like the ones for Arabic, Devanagari, Hebrew and Thai subtitles.
"""

import unicodedata
from pathlib import Path
from unittest.mock import patch

import numpy as np
import pytest
from khatt.fonts import font_path as khatt_font_path
from khatt.video import TextClip as ShapedTextClip
from loguru import logger
from moviepy import ColorClip, TextClip

from app.services import video as vd
from app.services.utils import subtitle_shaping

FONT_DIR = Path(__file__).resolve().parents[2] / "resource/fonts"
DEFAULT_FONT = str(FONT_DIR / "STHeitiMedium.ttc")
KOREAN_FONT = str(FONT_DIR / "NanumGothic-Bold.ttf")
LONG_KOREAN = "서울은 대한민국의 수도이며, 해마다 수많은 관광객이 찾아오는 도시입니다."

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


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("안녕하세요", True),
        ("Breaking news: 속보", True),
        ("ㅋㅋㅋ", True),
        (unicodedata.normalize("NFD", "한글"), True),
        ("₩99", False),
        ("你好、こんにちは", False),
        ("Hello world", False),
    ],
)
def test_korean_script_detection(text, expected):
    assert subtitle_shaping.needs_shaping(text) is expected


@no_character_is_skipped
@pytest.mark.parametrize("font", sorted(path.name for path in FONT_DIR.glob("*.tt[cf]")))
def test_every_bundled_font_draws_the_letters_and_not_boxes(font):
    selected = str(FONT_DIR / font)
    # Boxes would look the same for any two letters.
    assert not np.array_equal(drawn_pixels("한", selected), drawn_pixels("글", selected))
    assert np.array_equal(drawn_pixels("한글", selected), drawn_pixels("한글", KOREAN_FONT))
    assert vd.subtitle_font_supports_text(selected, "한글")


@no_character_is_skipped
def test_decomposed_letters_are_drawn_as_syllables():
    decomposed = unicodedata.normalize("NFD", "한글")
    assert np.array_equal(
        drawn_pixels(decomposed, DEFAULT_FONT), drawn_pixels("한글", DEFAULT_FONT)
    )


@no_character_is_skipped
def test_wrapping_preserves_decomposed_korean_syllables():
    text = unicodedata.normalize("NFD", "한국과학기술정보연구원\n인천국제공항공사입니다")
    wrapped, _ = vd.wrap_text(text, 972, font=DEFAULT_FONT, fontsize=100)
    assert wrapped == unicodedata.normalize("NFD", "한국과학기술정보연구\n원\n인천국제공항공사입니\n다")


def test_closing_mark_moves_with_the_whole_korean_syllable():
    # The final syllable 국 can also be written as 구 plus a trailing consonant.
    width = subtitle_shaping.text_width("대한민국", KOREAN_FONT, 60)
    wrapped, _ = vd.wrap_text("대한민구\u11a8”", width, font=DEFAULT_FONT, fontsize=60)
    assert wrapped == "대한민\n구\u11a8”"


def test_unreadable_font_falls_back(tmp_path):
    unreadable = tmp_path / "unreadable.ttf"
    unreadable.write_bytes(b"not a font")
    assert subtitle_shaping.resolve_font(str(unreadable), "안녕") == (KOREAN_FONT, True)


def test_font_with_korean_letters_is_kept(tmp_path):
    selected = tmp_path / "MyKoreanFont.ttf"
    selected.write_bytes(Path(KOREAN_FONT).read_bytes())
    assert subtitle_shaping.resolve_font(str(selected), "안녕") == (str(selected), False)


def test_selected_font_is_kept_when_the_fallback_does_not_help(monkeypatch):
    # An old letter that the bundled Korean font does not have either.
    assert subtitle_shaping.resolve_font(DEFAULT_FONT, "\ua960") == (DEFAULT_FONT, False)
    monkeypatch.setattr(subtitle_shaping, "_KOREAN_FALLBACK_FONT_NAME", "missing.ttf")
    assert subtitle_shaping.resolve_font(DEFAULT_FONT, "안녕") == (DEFAULT_FONT, False)
    assert not vd.subtitle_font_supports_text(DEFAULT_FONT, "안녕")


def test_long_korean_text_wraps_between_words():
    for max_width in range(300, 973, 61):
        wrapped, _ = vd.wrap_text(LONG_KOREAN, max_width, font=DEFAULT_FONT, fontsize=60)
        lines = wrapped.split("\n")
        assert " ".join(lines) == LONG_KOREAN
        assert all(
            subtitle_shaping.text_width(line, KOREAN_FONT, 60) <= max_width for line in lines
        )


def test_closing_mark_does_not_start_a_korean_line():
    text = "안녕하세요"
    max_width = subtitle_shaping.text_width(text, KOREAN_FONT, 60)

    wrapped, _ = vd.wrap_text(text + "”", max_width, font=DEFAULT_FONT, fontsize=60)

    assert wrapped.split("\n") == ["안녕하세", "요”"]


class _FakeAudio:
    duration = 5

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
def test_korean_cues_render_next_to_other_scripts(style, tmp_path):
    arabic_font = str(khatt_font_path(subtitle_shaping.FALLBACK_FONT))
    hebrew_font = str(khatt_font_path(subtitle_shaping.HEBREW_FALLBACK_FONT))
    expected_fonts = {
        LONG_KOREAN: KOREAN_FONT,
        "K-pop 한국 中文 日本語": KOREAN_FONT,
        "한국 สวัสดี": DEFAULT_FONT,
        "안녕 שלום": hebrew_font,
        "안녕 مرحبا": arabic_font,
        "이것은 हिन्दी": str(FONT_DIR / "NotoSansDevanagari-Regular.ttf"),
        "สวัสดี": str(FONT_DIR / "Charm-Bold.ttf"),
    }
    cues = [*expected_fonts, "Hello 你好"]
    subtitle_path = tmp_path / "subtitle.srt"
    subtitle_path.write_text(
        "".join(
            f"{index}\n00:00:0{index - 1},000 --> 00:00:0{index},000\n{cue}\n\n"
            for index, cue in enumerate(cues, start=1)
        ),
        encoding="utf-8",
    )
    params = vd.VideoParams(
        video_subject="test", font_size=60, stroke_width=2, bgm_type="", **style
    )
    messages = []
    sink = logger.add(lambda message: messages.append(str(message)), level="WARNING")
    try:
        with (
            patch.object(
                vd,
                "_open_video_clip_quietly",
                return_value=ColorClip((1080, 1920), color=(20, 30, 60), duration=len(cues)),
            ),
            patch.object(vd, "AudioFileClip", return_value=_FakeAudio()),
            patch.object(vd, "TextClip", wraps=TextClip) as moviepy_renderer,
            patch.object(
                subtitle_shaping, "ShapedTextClip", wraps=ShapedTextClip
            ) as khatt_renderer,
            patch.object(vd, "_write_videofile_with_codec_fallback"),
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

    def drawn(renderer):
        return [c.kwargs for c in renderer.call_args_list if {"size", "color"} <= set(c.kwargs)]

    fonts = [Path(call["font"]) for call in drawn(khatt_renderer)]
    assert fonts == [Path(font) for font in expected_fonts.values()]
    assert [call["text"] for call in drawn(moviepy_renderer)] == ["Hello 你好"]
    assert not any("skipped" in message for message in messages)
    assert sum("no Korean glyphs" in message for message in messages) == 1
