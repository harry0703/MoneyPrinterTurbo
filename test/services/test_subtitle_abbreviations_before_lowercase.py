import pytest

from app.utils import utils


@pytest.mark.parametrize(
    "script,lines",
    [
        # A lowercase word after the abbreviation means the sentence continues.
        ("The U.S. economy grew last year.", ["The U.S. economy grew last year"]),
        ("The U.K. market rose today.", ["The U.K. market rose today"]),
        ("We open at 9 a.m. sharp every day.", ["We open at 9 a.m. sharp every day"]),
        ("It closes at 5 p.m. on Fridays.", ["It closes at 5 p.m. on Fridays"]),
        (
            "Bring pens, paper, etc. and notebooks.",
            ["Bring pens", "paper", "etc. and notebooks"],
        ),
    ],
)
def test_script_split_keeps_an_abbreviation_before_a_lowercase_word(script, lines):
    assert utils.split_string_by_punctuations(script) == lines


@pytest.mark.parametrize(
    "script,lines",
    [
        # Before a capitalised word, or at the end, the stop still ends the line.
        ("She moved to the U.S. He stayed.", ["She moved to the U.S", "He stayed"]),
        ("We open at 9 a.m. Come early.", ["We open at 9 a.m", "Come early"]),
        ("We sell pens, paper, etc. Visit us.", ["We sell pens", "paper", "etc", "Visit us"]),
        ("She moved to the U.S.", ["She moved to the U.S"]),
    ],
)
def test_script_split_still_ends_a_line_where_a_sentence_can_end(script, lines):
    assert utils.split_string_by_punctuations(script) == lines
