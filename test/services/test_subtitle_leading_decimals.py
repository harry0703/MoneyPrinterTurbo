from datetime import timedelta

import pytest
from edge_tts import SubMaker
from edge_tts.srt_composer import Subtitle

from app.services import subtitle, voice
from app.utils import utils


@pytest.mark.parametrize(
    "script,lines",
    [
        ("It weighs .5 kg now.", ["It weighs .5 kg now"]),
        (".5 is a half. So is 0.5.", [".5 is a half", "So is 0.5"]),
        ("It costs $.99 today, not US$.89.", ["It costs $.99 today", "not US$.89"]),
        ("Prices fell (-.75 percent). Then rose.", ["Prices fell (-.75 percent)", "Then rose"]),
        ("First line\n.22 rifles", ["First line", ".22 rifles"]),
    ],
)
def test_script_split_keeps_the_dot_of_a_leading_decimal(script, lines):
    assert utils.split_string_by_punctuations(script) == lines


@pytest.mark.parametrize(
    "script,lines",
    [
        ("Sales rose 50%.2025 was better.", ["Sales rose 50%", "2025 was better"]),
        ("Wait...5 people came.", ["Wait", "5 people came"]),
        ("很好.2025年见。", ["很好", "2025年见"]),
    ],
)
def test_script_split_still_ends_a_sentence_at_a_dot_before_a_number(script, lines):
    assert utils.split_string_by_punctuations(script) == lines


# Words and times as Edge TTS returns them for en-US-AriaNeural.
CASES = [
    (
        "It weighs .5 kg now.",
        [("It", 0.1, 0.3), ("weighs", 0.3, 0.6), (".5", 0.6, 1.2), ("kg", 1.23, 1.6), ("now", 1.68, 2.0)],
        ["It weighs .5 kg now"],
    ),
    (
        "It costs $.99 today.",
        [("It", 0.1, 0.3), ("costs", 0.3, 0.7), ("$.99", 0.7, 1.6), ("today", 1.7, 2.1)],
        ["It costs $.99 today"],
    ),
]


@pytest.mark.parametrize("script,words,captions", CASES)
def test_tts_words_give_a_leading_decimal_and_its_sentence_one_subtitle(
    tmp_path, script, words, captions
):
    sub_maker = SubMaker()
    for index, (word, start, end) in enumerate(words, 1):
        sub_maker.cues.append(
            Subtitle(
                index=index,
                start=timedelta(seconds=start),
                end=timedelta(seconds=end),
                content=word,
            )
        )
    subtitle_file = tmp_path / "subtitle.srt"

    voice.create_subtitle(sub_maker, script, str(subtitle_file))

    assert [item[2] for item in subtitle.file_to_subtitles(str(subtitle_file))] == captions
