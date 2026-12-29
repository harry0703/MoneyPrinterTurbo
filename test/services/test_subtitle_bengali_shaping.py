"""Bengali subtitles must be readable with every bundled font.

The other bundled fonts have no Bengali letters, so they were drawn as boxes, and Bengali
needs shaping to put vowel signs and conjuncts in place. These tests check the drawn glyphs,
like the ones for Arabic, Devanagari, Hebrew, Korean and Thai subtitles.
"""

import tomllib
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

ROOT = Path(__file__).resolve().parents[2]
FONT_DIR = ROOT / "resource/fonts"
DEFAULT_FONT = str(FONT_DIR / "STHeitiMedium.ttc")
BENGALI_FONT = str(FONT_DIR / "NotoSansBengali-Bold.ttf")
LONG_BENGALI = "প্রতিদিন সকালে এক গ্লাস পানি পান করলে শরীর সুস্থ থাকে এবং মন ভালো থাকে।"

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
        ("আমার সোনার বাংলা", True),
        ("Breaking news: খবর", True),
        ("অসমীয়া ৰৱ", True),
        ("৳99", False),
        ("Hello world।", False),
    ],
)
def test_bengali_script_detection(text, expected):
    assert subtitle_shaping.needs_shaping(text) is expected


@no_character_is_skipped
@pytest.mark.parametrize("font", sorted(path.name for path in FONT_DIR.glob("*.tt[cf]")))
def test_every_bundled_font_draws_the_letters_and_not_boxes(font):
    selected = str(FONT_DIR / font)
    # Boxes would look the same for any two letters.
    assert not np.array_equal(drawn_pixels("ক", selected), drawn_pixels("গ", selected))
    assert np.array_equal(drawn_pixels("বাংলা", selected), drawn_pixels("বাংলা", BENGALI_FONT))
    assert vd.subtitle_font_supports_text(selected, "বাংলা ৫০০")


@no_character_is_skipped
def test_vowel_sign_is_drawn_before_its_letter():
    # In "কা" the vowel sign follows the letter, and in "কে" it stands before it.
    letter = drawn_pixels("ক", DEFAULT_FONT)
    after = drawn_pixels("কা", DEFAULT_FONT)
    before = drawn_pixels("কে", DEFAULT_FONT)
    width = letter.shape[1] * 3 // 4
    height = letter.shape[0]
    assert np.array_equal(after[-height:, :width], letter[:, :width])
    assert not np.array_equal(before[-height:, :width], letter[:, :width])
    assert np.array_equal(before[-height:, -width:], letter[:, -width:])


@no_character_is_skipped
def test_conjunct_is_drawn_as_one_glyph():
    def width(text):
        return subtitle_shaping.text_width(text, BENGALI_FONT, 100)

    assert width("ক্ষ") < width("কষ") * 0.8


def test_bengali_after_another_script_starts_its_own_run():
    # khatt shapes a run by its first letter, so "iPhone কি" would be shaped as Latin.
    run_break = subtitle_shaping.LRM + subtitle_shaping.RLM
    prepare = subtitle_shaping._prepare_khatt_text
    assert prepare("iPhone কিনুন") == f"iPhone {run_break}কিনুন"
    assert prepare("हिन्दी বাংলা ไทย") == f"हिन्दी {run_break}বাংলা {run_break}ไทย"
    assert prepare("কিনুন") == "কিনুন"


def test_unreadable_font_falls_back(tmp_path):
    unreadable = tmp_path / "unreadable.ttf"
    unreadable.write_bytes(b"not a font")
    assert subtitle_shaping.resolve_font(str(unreadable), "বাংলা") == (BENGALI_FONT, True)


def test_font_with_bengali_letters_is_kept(tmp_path):
    selected = tmp_path / "MyBengaliFont.ttf"
    selected.write_bytes(Path(BENGALI_FONT).read_bytes())
    assert subtitle_shaping.resolve_font(str(selected), "বাংলা") == (str(selected), False)


def test_selected_font_is_kept_when_the_bengali_font_is_missing(monkeypatch):
    monkeypatch.setattr(subtitle_shaping, "_BENGALI_FALLBACK_FONT_NAME", "missing.ttf")
    assert subtitle_shaping.resolve_font(DEFAULT_FONT, "বাংলা") == (DEFAULT_FONT, False)
    assert not vd.subtitle_font_supports_text(DEFAULT_FONT, "বাংলা")


def test_long_bengali_text_wraps_between_words():
    for max_width in range(300, 973, 61):
        wrapped, _ = vd.wrap_text(LONG_BENGALI, max_width, font=DEFAULT_FONT, fontsize=60)
        lines = wrapped.split("\n")
        assert " ".join(lines) == LONG_BENGALI
        assert all(
            subtitle_shaping.text_width(
                line, BENGALI_FONT, 60, fallbacks=[DEFAULT_FONT]
            )
            <= max_width
            for line in lines
        )


def test_bengali_font_and_its_license_are_packaged():
    with (ROOT / "pyproject.toml").open("rb") as pyproject:
        targets = tomllib.load(pyproject)["tool"]["hatch"]["build"]["targets"]
    for name in ("NotoSansBengali-Bold.ttf", "NotoSansBengali-OFL.txt"):
        assert (FONT_DIR / name).is_file()
        assert (
            targets["wheel"]["force-include"][f"resource/fonts/{name}"]
            == f"app/_assets/resource/fonts/{name}"
        )
        assert f"/resource/fonts/{name}" in targets["sdist"]["include"]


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
def test_bengali_cues_render_next_to_other_scripts(style, tmp_path):
    arabic_font = str(khatt_font_path(subtitle_shaping.FALLBACK_FONT))
    hebrew_font = str(khatt_font_path(subtitle_shaping.HEBREW_FALLBACK_FONT))
    expected_fonts = {
        LONG_BENGALI: BENGALI_FONT,
        "iPhone কিনুন 中文": BENGALI_FONT,
        "বাংলা สวัสดี": DEFAULT_FONT,
        "বাংলা 한국": DEFAULT_FONT,
        "বাংলা שלום": hebrew_font,
        "বাংলা مرحبا": arabic_font,
        "বাংলা हिन्दी": str(FONT_DIR / "NotoSansDevanagari-Regular.ttf"),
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
    assert sum("no Bengali glyphs" in message for message in messages) == 1
