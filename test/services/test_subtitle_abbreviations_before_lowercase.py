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
        ("A.I. is changing how we work.", ["A.I. is changing how we work"]),
        ("She has a Ph.D. in physics.", ["She has a Ph.D. in physics"]),
        ("The U.S.A. won, and Washington D.C. was loud.", ["The U.S.A. won", "and Washington D.C. was loud"]),
        ("He took an M.B.A. course.", ["He took an M.B.A. course"]),
        ("Apple Inc. was founded in 1976.", ["Apple Inc. was founded in 1976"]),
        ("Martin Luther King Jr. was born in Atlanta.", ["Martin Luther King Jr. was born in Atlanta"]),
        ("It takes approx. five minutes.", ["It takes approx. five minutes"]),
        # A hyphen, dash or apostrophe right after the stop continues the word.
        ("The U.S.-based company grew.", ["The U.S.-based company grew"]),
        ("U.S.–China trade talks", ["U.S.–China trade talks"]),
        ("Open 9 a.m.-5 p.m. daily.", ["Open 9 a.m.-5 p.m. daily"]),
        ("The U.S.'s economy grew. It's big.", ["The U.S.'s economy grew", "It's big"]),
        ("Tiffany & Co.’s ring", ["Tiffany & Co.’s ring"]),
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
        ("We love A.I. It helps us.", ["We love A.I", "It helps us"]),
        ("He works at Apple Inc. They hired him.", ["He works at Apple Inc", "They hired him"]),
        ("He said 'I live in the U.S.' Then he left.", ["He said 'I live in the U.S.'", "Then he left"]),
        ("She moved to the U.S. - He stayed.", ["She moved to the U.S", "- He stayed"]),
        # One letter or a word before the stop is no abbreviation.
        ("this is plan b. we go now.", ["this is plan b", "we go now"]),
        ("visit example.com. then call us.", ["visit example.com", "then call us"]),
    ],
)
def test_script_split_still_ends_a_line_where_a_sentence_can_end(script, lines):
    assert utils.split_string_by_punctuations(script) == lines
