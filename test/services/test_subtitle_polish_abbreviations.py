import pytest
from edge_tts import SubMaker

from app.providers.tts.audio import populate_legacy_submaker_with_full_text
from app.utils import utils


def test_polish_example_does_not_get_a_separate_timing_for_np():
    timeline = populate_legacy_submaker_with_full_text(
        SubMaker(), "Jedz owoce, np. jabłka i gruszki.", 3.0
    )
    assert timeline.subs == ["Jedz owoce", "np. jabłka i gruszki"]
    assert timeline.offset == [(0, 10_000_000), (10_000_000, 30_000_000)]


@pytest.mark.parametrize(
    "script,lines",
    [
        ("Np. kawa albo herbata.", ["Np. kawa albo herbata"]),
        ("Znam m.in. Kraków. A ty?", ["Znam m.in. Kraków", "A ty"]),
        ("M.in.\u00a0Warszawa i Gdańsk.", ["M.in.\u00a0Warszawa i Gdańsk"]),
        ("To problem z klasy NP. Co dalej?", ["To problem z klasy NP", "Co dalej"]),
        ("Użyj np.\nJabłka.", ["Użyj np", "Jabłka"]),
    ],
)
def test_polish_abbreviations_inside_sentences(script, lines):
    assert utils.split_string_by_punctuations(script) == lines
