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


def test_wrap_keeps_a_closing_mark_with_its_word_before_a_full_line():
    # "Starbucks》" does not fit the first line, and the second line is already
    # full, so the text after the mark needs a third line.
    text = "我最近读完了一本名叫《Starbucks》的书觉得里面的故事很精彩"

    wrapped, _ = wrap_text(text, MAX_WIDTH, font=FONT_PATH, fontsize=60)

    lines = wrapped.splitlines()
    assert lines == [
        "我最近读完了一本名叫",
        "《Starbucks》的书觉得里面的故事",
        "很精彩",
    ]
    assert all(_width(line, 60) <= MAX_WIDTH for line in lines)


@pytest.mark.parametrize(
    "text, width_of, lines",
    [
        # Closing marks after ordinary characters, one or several in a row.
        ("今天天气真好》我们出去玩吧", "今天天气真好", ["今天天气真", "好》我们出去", "玩吧"]),
        ("他说「今天真好。」我们出去玩", "他说「今天真好。", ["他说「今天真", "好。」我们出去玩"]),
        # An opening mark does not end a line.
        ("我喜欢的是《红楼梦》", "我喜欢的是《", ["我喜欢的是", "《红楼梦》"]),
        ("我喜欢的是“红楼梦”", "我喜欢的是“", ["我喜欢的是", "“红楼梦”"]),
        # The comma ends a phrase here, so the word after it can start a line.
        ("今天真好,Starbucks很近", "今天真好,Star", ["今天真好,", "Starbucks很", "近"]),
    ],
)
def test_wrap_keeps_opening_and_closing_marks_with_chinese_text(text, width_of, lines):
    max_width = _width(width_of, 60) + 5

    wrapped, _ = wrap_text(text, max_width, font=FONT_PATH, fontsize=60)

    assert wrapped.splitlines() == lines


def test_wrap_splits_a_word_that_fits_a_line_only_without_its_closing_mark():
    max_width = _width("Starbucks", 60) + 5

    wrapped, _ = wrap_text("去Starbucks》了", max_width, font=FONT_PATH, fontsize=60)

    lines = wrapped.splitlines()
    assert "".join(lines) == "去Starbucks》了"
    assert not any(line.startswith("》") for line in lines)
    assert all(_width(line, 60) <= max_width for line in lines)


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
