import pytest

from app.utils import utils


@pytest.mark.parametrize(
    "script,lines",
    [
        ("Пейте жидкость, т. е. воду.", ["Пейте жидкость", "т. е. воду"]),
        ("Пейте жидкость, т.\tе.\tводу.", ["Пейте жидкость", "т.\tе.\tводу"]),
        ("Это важно, т.  к.  вода полезна.", ["Это важно", "т.  к.  вода полезна"]),
        ("Это важно, т.\u00a0к. вода полезна.", ["Это важно", "т.\u00a0к. вода полезна"]),
        # "и т. д." can end a sentence, so only the dot inside it stays.
        ("Чай, кофе и т. д. Пейте воду.", ["Чай", "кофе и т. д", "Пейте воду"]),
        ("Чай, кофе и т. п.", ["Чай", "кофе и т. п"]),
        ("Это буква т. Дальше буква у.", ["Это буква т", "Дальше буква у"]),
    ],
)
def test_script_split_keeps_russian_abbreviations_together(script, lines):
    assert utils.split_string_by_punctuations(script) == lines
