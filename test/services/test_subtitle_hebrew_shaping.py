"""Hebrew subtitles must be readable with every font, and run from right to left.

None of the bundled fonts has Hebrew letters, so they were drawn as boxes. With a Hebrew
font, Pillow without Raqm, as on Windows, drew the letters from left to right. These
tests check the drawn glyphs, like the ones for Arabic, Devanagari and Thai subtitles.
"""

from pathlib import Path
from unittest.mock import patch

import numpy as np
import pytest
from khatt.fonts import font_path as khatt_font_path
from khatt.video import TextClip as ShapedTextClip
from loguru import logger
from moviepy import ColorClip, TextClip
from PIL import ImageDraw

from app.services import video as vd
from app.services.utils import subtitle_shaping

FONT_DIR = Path(__file__).resolve().parents[2] / "resource/fonts"
DEFAULT_FONT = str(FONT_DIR / "STHeitiMedium.ttc")
HEBREW_FONT = str(khatt_font_path("rubik"))
ARABIC_FALLBACK = str(khatt_font_path(subtitle_shaping.FALLBACK_FONT))
RLM = subtitle_shaping.RLM
LONG_HEBREW = "ירושלים היא אחת הערים העתיקות בעולם, ומיליוני תיירים מבקרים בה בכל שנה."

# khatt warns when it cuts off text or its outline, and when no font has a character.
pytestmark = pytest.mark.filterwarnings("error::khatt.TextOverflowWarning")
no_character_is_skipped = pytest.mark.filterwarnings(
    "error::khatt.UnsupportedCharacterWarning"
)


def drawn_pixels(text, font):
    clip = subtitle_shaping.text_clip(
        TextClip, text=text, font=font, font_size=100, color="white"
    )
    pixels = clip.mask.get_frame(0) > 0.5
    rows = np.nonzero(pixels.any(axis=1))[0]
    columns = np.nonzero(pixels.any(axis=0))[0]
    return pixels[rows.min() : rows.max() + 1, columns.min() : columns.max() + 1]


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("שלום עולם", True),
        ("Breaking news: חדשות", True),
        ("\ufb2a", True),  # The presentation form of shin with its dot.
        ("₪99", False),
        ("Hello world", False),
    ],
)
def test_hebrew_script_detection(text, expected):
    assert subtitle_shaping.needs_shaping(text) is expected


@no_character_is_skipped
@pytest.mark.parametrize("font", [DEFAULT_FONT, HEBREW_FONT], ids=["default", "hebrew"])
def test_letters_run_from_right_to_left(font):
    # Lamed is the only letter that rises above the others. In "לאא" it comes first,
    # so it is drawn on the right.
    pixels = drawn_pixels("לאא", font)
    top_columns = np.nonzero(pixels[:5].any(axis=0))[0]
    assert top_columns.min() > pixels.shape[1] / 2


@no_character_is_skipped
def test_default_font_draws_the_letters_and_not_boxes():
    # Boxes would look the same for any two letters.
    assert not np.array_equal(drawn_pixels("א", DEFAULT_FONT), drawn_pixels("ש", DEFAULT_FONT))
    assert np.array_equal(drawn_pixels("שלום", DEFAULT_FONT), drawn_pixels("שלום", HEBREW_FONT))


def test_never_uses_pillow_text_layout(monkeypatch):
    # The result must not depend on whether Pillow has Raqm.
    def forbidden(*_args, **_kwargs):
        raise AssertionError("Pillow text layout must not be used for Hebrew subtitles")

    monkeypatch.setattr(ImageDraw.ImageDraw, "text", forbidden)
    monkeypatch.setattr(ImageDraw.ImageDraw, "multiline_text", forbidden)
    assert drawn_pixels("שלום עולם", HEBREW_FONT).any()


def test_font_without_hebrew_letters_falls_back(tmp_path):
    unreadable = tmp_path / "unreadable.ttf"
    unreadable.write_bytes(b"not a font")
    for selected in (DEFAULT_FONT, str(unreadable)):
        assert subtitle_shaping.resolve_font(selected, "שלום") == (HEBREW_FONT, True)
        assert vd.subtitle_font_supports_text(selected, "שלום")


def test_font_with_hebrew_letters_is_kept():
    # Only a cantillation mark is missing, and the fallback font does not have it either.
    assert subtitle_shaping.resolve_font(HEBREW_FONT, "בְּרֵאשִׁ֖ית") == (HEBREW_FONT, False)


def test_long_hebrew_text_wraps_by_its_shaped_width():
    for max_width in range(240, 973, 61):
        wrapped, _ = vd.wrap_text(LONG_HEBREW, max_width, font=DEFAULT_FONT, fontsize=60)
        lines = wrapped.split("\n")
        assert " ".join(line.lstrip(RLM) for line in lines) == LONG_HEBREW
        assert all(line.startswith(RLM) for line in lines)
        assert all(
            subtitle_shaping.text_width(line, HEBREW_FONT, 60) <= max_width for line in lines
        )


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
def test_hebrew_cues_render_next_to_other_scripts(style, tmp_path):
    expected_fonts = {
        LONG_HEBREW: HEBREW_FONT,
        "שלום 你好 iPhone": HEBREW_FONT,
        "مرحبا שלום": ARABIC_FALLBACK,
        "مرحبا بالعالم": ARABIC_FALLBACK,
        "สวัสดี": str(FONT_DIR / "Charm-Bold.ttf"),
    }
    cues = [*expected_fonts, "Hello world"]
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
    assert [call["text"] for call in drawn(moviepy_renderer)] == ["Hello world"]
    assert not any("skipped" in message for message in messages)
    assert sum("no Hebrew glyphs" in message for message in messages) == 1
