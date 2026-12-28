import pytest

from app.utils import utils


@pytest.mark.parametrize(
    "script,lines",
    [
        ("Learn Web3.js and Vue3.js. Start now.", ["Learn Web3.js and Vue3.js", "Start now"]),
        ("Visit mp3.com today.", ["Visit mp3.com today"]),
        # A number, a capital letter and Chinese text after the dot still start a new line.
        ("There were 42.then it ended", ["There were 42", "then it ended"]),
        ("Buy an iPhone 15 or a P40.Then relax", ["Buy an iPhone 15 or a P40", "Then relax"]),
        ("我买了P40.然后回家", ["我买了P40", "然后回家"]),
    ],
)
def test_script_split_keeps_a_name_with_a_digit_before_its_dot(script, lines):
    assert utils.split_string_by_punctuations(script) == lines
