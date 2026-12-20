from pathlib import Path

import pytest
from PIL import ImageFont

from app.services.video import wrap_text

FONT_PATH = str(
    Path(__file__).resolve().parents[2] / "resource/fonts/STHeitiMedium.ttc"
)
# The text width of a 1080 px wide video: 90% of the frame.
MAX_WIDTH = 972


def _width(text, fontsize):
    left, _, right, _ = ImageFont.truetype(FONT_PATH, fontsize).getbbox(text)
    return right - left


@pytest.mark.parametrize(
    "text, fontsize, lines",
    [
        (
            "他每天早上都会去Starbucks买一杯拿铁咖啡",
            80,
            ["他每天早上都会去", "Starbucks买一杯拿铁咖啡"],
        ),
        (
            "据统计2024年全球销量达到了1,250,000台左右",
            60,
            ["据统计2024年全球销量达到了", "1,250,000台左右"],
        ),
        (
            "新幹線の往復の料金は27,740円かかります",
            80,
            ["新幹線の往復の料金は", "27,740円かかります"],
        ),
    ],
)
def test_wrap_keeps_words_and_numbers_inside_chinese_or_japanese_whole(
    text, fontsize, lines
):
    wrapped, height = wrap_text(text, MAX_WIDTH, font=FONT_PATH, fontsize=fontsize)

    assert wrapped.splitlines() == lines
    assert all(_width(line, fontsize) <= MAX_WIDTH for line in lines)
    ascent, descent = ImageFont.truetype(FONT_PATH, fontsize).getmetrics()
    assert height == len(lines) * (ascent + descent)


def test_wrap_moves_a_whole_word_to_the_closing_mark_after_it():
    # The closing mark must not start a line, so the word before it moves down.
    text = "大家都喜欢喝Starbucks》这本书"
    max_width = _width("大家都喜欢喝Starbucks", 60) + 5

    wrapped, _ = wrap_text(text, max_width, font=FONT_PATH, fontsize=60)

    assert wrapped.splitlines() == ["大家都喜欢喝", "Starbucks》这本书"]


def test_wrap_still_splits_a_word_wider_than_a_line():
    text = "他说Supercalifragilisticexpialidocious很难念"

    wrapped, _ = wrap_text(text, 400, font=FONT_PATH, fontsize=60)

    lines = wrapped.splitlines()
    assert "".join(lines) == text
    assert all(_width(line, 60) <= 400 for line in lines)


def test_wrap_still_fills_lines_of_chinese_text():
    text = "今天我们来聊聊怎样才能每天早睡早起保持身体健康"

    wrapped, _ = wrap_text(text, MAX_WIDTH, font=FONT_PATH, fontsize=60)

    assert wrapped.splitlines() == [text[:16], text[16:]]
