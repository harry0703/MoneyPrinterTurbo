import pytest

from app.utils import utils


@pytest.mark.parametrize(
    "script,lines",
    [
        (
            "This phone is the No. 1 seller in Japan. Everyone wants one.",
            ["This phone is the No. 1 seller in Japan", "Everyone wants one"],
        ),
        (
            "Fig. 3 shows the trend in Vol. 2, pp. 10 to 12. See the chart.",
            ["Fig. 3 shows the trend in Vol. 2", "pp. 10 to 12", "See the chart"],
        ),
        (
            "На стр. 12 показан график. В табл. 2 есть ответ.",
            ["На стр. 12 показан график", "В табл. 2 есть ответ"],
        ),
        ("Стр.\u00a012. Табл.  2.", ["Стр.\u00a012", "Табл.  2"]),
        ("It weighs approx. 50 kg. Lift it.", ["It weighs approx. 50 kg", "Lift it"]),
        (
            "Approx. 3 in 10 failed. See p. 12, Ch. 3 and Nos. 1 to 4.",
            ["Approx. 3 in 10 failed", "See p. 12", "Ch. 3 and Nos. 1 to 4"],
        ),
        (
            "It happened on Jan. 5 and again on Sept. 9. Snow fell both times.",
            [
                "It happened on Jan. 5 and again on Sept. 9",
                "Snow fell both times",
            ],
        ),
    ],
)
def test_script_split_keeps_an_abbreviation_with_the_number_after_it(script, lines):
    assert utils.split_string_by_punctuations(script) == lines


@pytest.mark.parametrize(
    "script,lines",
    [
        ("Я ел рис. 2 часа спустя.", ["Я ел рис", "2 часа спустя"]),
        ("Это монстр. 3 метра.", ["Это монстр", "3 метра"]),
        ("См. стр. Далее табл. Конец.", ["См", "стр", "Далее табл", "Конец"]),
        # A lowercase "no." ends a sentence even before a number, and a
        # capitalised abbreviation before a word can end one too.
        (
            "He said no. 5 people had already left.",
            ["He said no", "5 people had already left"],
        ),
        (
            "The answer is No. Five people heard it.",
            ["The answer is No", "Five people heard it"],
        ),
        (
            "It happened in Jan. Snow fell all day.",
            ["It happened in Jan", "Snow fell all day"],
        ),
    ],
)
def test_script_split_still_ends_a_line_where_a_sentence_can_end(script, lines):
    assert utils.split_string_by_punctuations(script) == lines
