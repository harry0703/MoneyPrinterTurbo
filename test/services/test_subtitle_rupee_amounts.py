import pytest

from app.utils import utils


@pytest.mark.parametrize(
    "script,lines",
    [
        ("The fee is Rs. 1,250.50. Pay now.", ["The fee is Rs. 1,250.50", "Pay now"]),
        ("फीस रु. ५०० है। आज भरें।", ["फीस रु. ५०० है", "आज भरें"]),
        ("किराया (रु. 500) जमा करें।", ["किराया (रु. 500) जमा करें"]),
        ("रु.५०० काफी हैं।", ["रु.५०० काफी हैं"]),
        ("₹.50 per unit. Check the price.", ["₹.50 per unit", "Check the price"]),
        ("The three Rs. Learn them.", ["The three Rs", "Learn them"]),
        (
            "अगला स्टेशन बेंगलुरु. ५ मिनट का ठहराव है।",
            ["अगला स्टेशन बेंगलुरु", "५ मिनट का ठहराव है"],
        ),
    ],
)
def test_script_split_keeps_rupee_amounts_intact(script, lines):
    assert utils.split_string_by_punctuations(script) == lines
