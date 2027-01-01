import pytest
from edge_tts import SubMaker

from app.providers.tts.audio import populate_legacy_submaker_with_full_text
from app.services import subtitle, voice
from app.utils import utils


@pytest.mark.parametrize(
    "script,lines",
    [
        (
            "Two tips:\n1. Drink water.\n2. Sleep early, every day.",
            ["Two tips", "1. Drink water", "2. Sleep early", "every day"],
        ),
        ("1. 多喝水。\n2.早点睡。\n10、多运动。", ["1. 多喝水", "2.早点睡", "10、多运动"]),
        ("1. 5 glasses of water a day.", ["1. 5 glasses of water a day"]),
        # A list inside a paragraph.
        (
            "三个好习惯：1. 早起。2. 多喝水，每天8杯。3、运动。",
            ["三个好习惯", "1. 早起", "2. 多喝水", "每天8杯", "3、运动"],
        ),
        ("1.早起；2.运动；3.读书。", ["1.早起", "2.运动", "3.读书"]),
        (
            'Two tips: 1. Say "No." 2. Sleep early, every day.',
            ["Two tips", '1. Say "No."', "2. Sleep early", "every day"],
        ),
        ("1. 朝起きる。2. 運動する。", ["1. 朝起きる", "2. 運動する"]),
        ("三个习惯：1. 早起。\n2. 运动。", ["三个习惯", "1. 早起", "2. 运动"]),
    ],
)
def test_script_split_keeps_a_list_number_with_its_item(script, lines):
    assert utils.split_string_by_punctuations(script) == lines


@pytest.mark.parametrize(
    "script,lines",
    [
        # Years, countdowns, decimals, a number alone on its line and one that ends a sentence.
        ("It was 2024. Then it rained.", ["It was 2024", "Then it rained"]),
        ("He turned 5. We had cake.", ["He turned 5", "We had cake"]),
        ("2024. What a year!", ["2024", "What a year"]),
        ("3. 2. 1. Go!", ["3", "2", "1", "Go"]),
        ("The answer is\n42.\nThank you.", ["The answer is", "42", "Thank you"]),
        ("1.5 litres. Every day.", ["1.5 litres", "Every day"]),
        # Inside a line, only a number in a list that goes on by one is a list number.
        ("The score is: 1. Well done.", ["The score is", "1", "Well done"]),
        ("I have 1. You have 2. We have 3.", ["I have 1", "You have 2", "We have 3"]),
        ("Ages: 9. Then: 10. Done.", ["Ages", "9", "Then", "10", "Done"]),
        ("比分是2:1。2.5万人到场。", ["比分是2:1", "2.5万人到场"]),
        ("Ready: 3. 2. 1. Go!", ["Ready", "3", "2", "1", "Go"]),
        ("The answer is: 1.\nNext, 2. Done.", ["The answer is", "1", "Next", "2", "Done"]),
    ],
)
def test_script_split_still_ends_a_line_after_other_numbers(script, lines):
    assert utils.split_string_by_punctuations(script) == lines


@pytest.mark.parametrize(
    "script", ["1. Drink water.\n2. Sleep early.", "1. Drink water. 2. Sleep early."]
)
def test_list_number_gets_no_subtitle_of_its_own(tmp_path, script):
    subtitle_file = tmp_path / "subtitle.srt"
    sub_maker = populate_legacy_submaker_with_full_text(SubMaker(), script, 4.0)

    voice.create_subtitle(sub_maker, script, str(subtitle_file))

    cues = subtitle.file_to_subtitles(str(subtitle_file))
    assert [text for _, _, text in cues] == ["1. Drink water", "2. Sleep early"]


def test_whisper_correction_joins_the_cue_of_a_list_number(tmp_path):
    subtitle_file = tmp_path / "subtitle.srt"
    subtitle_file.write_text(
        "1\n00:00:00,000 --> 00:00:00,300\n1\n\n"
        "2\n00:00:00,500 --> 00:00:01,500\nDrink water\n\n"
        "3\n00:00:02,000 --> 00:00:02,300\n2\n\n"
        "4\n00:00:02,500 --> 00:00:03,500\nSleep early\n\n",
        encoding="utf-8",
    )

    subtitle.correct(str(subtitle_file), "1. Drink water.\n2. Sleep early.")

    assert [
        (times, text) for _, times, text in subtitle.file_to_subtitles(str(subtitle_file))
    ] == [
        ("00:00:00,000 --> 00:00:01,500", "1. Drink water"),
        ("00:00:02,000 --> 00:00:03,500", "2. Sleep early"),
    ]
