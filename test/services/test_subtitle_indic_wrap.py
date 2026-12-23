"""Indic subtitle wrapping must not split conjuncts at the virama.

Bengali ক্ষ is ক + ্ (virama) + ষ. The virama is a combining mark, so it
stays with the previous letter, but the following consonant must stay in
the same unit too — otherwise a narrow subtitle line can end in ক্ and
the conjunct renders broken.
"""

from pathlib import Path

from app.services.video import wrap_text

FONT_DIR = Path(__file__).resolve().parents[2] / "resource/fonts"
DEFAULT_FONT = str(FONT_DIR / "STHeitiMedium.ttc")
VIRAMA = "্"


def test_wrap_text_keeps_bengali_conjuncts_together():
    text = "ক্ষমা স্ত্রী ক্ত" * 6
    wrapped, _ = wrap_text(text, 220, font=DEFAULT_FONT, fontsize=60)
    lines = wrapped.split("\n")
    assert len(lines) > 1
    for line in lines:
        assert not line.rstrip().endswith(VIRAMA), line
    # Removing the inserted breaks (and spaces) restores the original text.
    assert wrapped.replace("\n", "").replace(" ", "") == text.replace(" ", "")


def test_wrap_text_keeps_devanagari_conjuncts_together():
    text = "क्षमा स्त्री" * 6
    wrapped, _ = wrap_text(text, 220, font=DEFAULT_FONT, fontsize=60)
    for line in wrapped.split("\n"):
        assert not line.rstrip().endswith("्"), line
