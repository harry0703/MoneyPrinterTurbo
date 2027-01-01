"""A number can be an entire cue, especially in word-by-word subtitles."""

from pathlib import Path

import numpy as np
import pytest
from moviepy import TextClip

from app.services import video
from app.services.utils import subtitle_shaping

FONT_DIR = Path(__file__).resolve().parents[2] / "resource/fonts"
DEFAULT_FONT = str(FONT_DIR / "STHeitiMedium.ttc")


@pytest.mark.parametrize("digits", ["١٢", "۱۲", "१२", "๑๒"])
@pytest.mark.filterwarnings("error::khatt.UnsupportedCharacterWarning")
def test_digit_cues_draw_distinct_glyphs_with_the_default_font(digits):
    font = subtitle_shaping.video_font(DEFAULT_FONT, digits)
    masks = []
    for digit in digits:
        with subtitle_shaping.text_clip(
            TextClip, shaped_font=font, text=digit, font=DEFAULT_FONT,
            font_size=80, color="white",
        ) as clip:
            masks.append(clip.mask.get_frame(0) > 0.5)

    # The missing-glyph box is identical for both digits.
    assert all(mask.any() for mask in masks)
    assert not np.array_equal(masks[0], masks[1])
    assert video.subtitle_font_supports_text(DEFAULT_FONT, digits)


def test_wrapping_measures_the_digits_with_the_fallback_font():
    text = "१२३ ४५६"
    font = str(FONT_DIR / "NotoSansDevanagari-Regular.ttf")
    width = subtitle_shaping.text_width(text, font, 60)
    wrapped, _ = video.wrap_text(text, width, font=DEFAULT_FONT, fontsize=60)
    assert wrapped == text


def test_digits_already_covered_by_the_selected_font_use_native_text():
    options = {"text": "๑๒๓", "font": str(FONT_DIR / "Charm-Bold.ttf")}
    assert subtitle_shaping.text_clip(lambda **kw: kw, **options) == options


def test_missing_fallback_still_reports_unsupported_digits(monkeypatch):
    monkeypatch.setattr(subtitle_shaping, "_thai_fallback_font", lambda: None)
    assert not video.subtitle_font_supports_text(DEFAULT_FONT, "๑๒๓")
