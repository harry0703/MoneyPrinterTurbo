from datetime import timedelta

import pytest
from edge_tts import SubMaker
from edge_tts.srt_composer import Subtitle

from app.services import subtitle, voice
from app.utils import utils


@pytest.mark.parametrize(
    "script,lines",
    [
        ("Python vs. JavaScript. Which is faster?", ["Python vs. JavaScript", "Which is faster"]),
        ("Pick a fruit, E.g. an apple.", ["Pick a fruit", "E.g. an apple"]),
        ("A cool room (i.e. below 20 degrees) helps.", ["A cool room (i.e. below 20 degrees) helps"]),
    ],
)
def test_script_split_keeps_an_abbreviation_with_the_words_after_it(script, lines):
    assert utils.split_string_by_punctuations(script) == lines


@pytest.mark.parametrize(
    "script,lines",
    [
        # "etc.", "a.m." and "U.S." can end a sentence.
        ("We sell pens, paper, etc. Visit us.", ["We sell pens", "paper", "etc", "Visit us"]),
        ("We open at 9 a.m. Come early.", ["We open at 9 a.m", "Come early"]),
        ("She moved to the U.S. He stayed.", ["She moved to the U.S", "He stayed"]),
        # A word that only ends like one of the abbreviations ends its sentence.
        ("He bought three TVs. Then he left.", ["He bought three TVs", "Then he left"]),
        # At the end of a line the stop still ends it.
        ("Cats vs.\nDogs", ["Cats vs", "Dogs"]),
        ("Cats vs.", ["Cats vs"]),
    ],
)
def test_script_split_still_ends_a_line_where_a_sentence_can_end(script, lines):
    assert utils.split_string_by_punctuations(script) == lines


# Word boundaries Edge TTS (edge-tts 7.3.1) returned for these scripts with
# en-US-JennyNeural, with their start and end times in seconds. The word after each
# abbreviation starts 0.0125 s after it, the gap between any two words.
CASES = [
    (
        "Today it is Python vs. JavaScript. Which one is faster?",
        [
            ("Today", 0.1, 0.4625),
            ("it", 0.475, 0.575),
            ("is", 0.5875, 0.7),
            ("Python", 0.7125, 1.1375),
            ("vs.", 1.15, 1.4875),
            ("JavaScript", 1.5, 2.2625),
            ("Which", 3.125, 3.375),
            ("one", 3.3875, 3.525),
            ("is", 3.5375, 3.675),
            ("faster", 3.6875, 4.325),
        ],
        ["Today it is Python vs. JavaScript", "Which one is faster"],
    ),
    (
        "Use a fast language, e.g. Rust or Go. It will save you time.",
        [
            ("Use", 0.1, 0.35),
            ("a", 0.3625, 0.425),
            ("fast", 0.4375, 0.8375),
            ("language", 0.85, 1.3875),
            ("e.g.", 1.5375, 1.825),
            ("Rust", 1.8375, 2.225),
            ("or", 2.3, 2.4375),
            ("Go", 2.45, 2.8375),
            ("It", 3.7, 3.8375),
            ("will", 3.85, 3.975),
            ("save", 3.9875, 4.2375),
            ("you", 4.25, 4.3875),
            ("time", 4.4, 4.8875),
        ],
        ["Use a fast language", "e.g. Rust or Go", "It will save you time"],
    ),
    (
        "Sleep in a cool room, i.e. below 20 degrees. It helps a lot.",
        [
            ("Sleep", 0.1, 0.425),
            ("in", 0.4375, 0.525),
            ("a", 0.5375, 0.6),
            ("cool", 0.6125, 0.875),
            ("room", 0.8875, 1.1875),
            ("i.e.", 1.3375, 1.525),
            ("below", 1.5375, 1.825),
            ("20 degrees", 1.8375, 2.8375),
            ("It", 3.7, 3.8375),
            ("helps", 3.85, 4.125),
            ("a", 4.1375, 4.2),
            ("lot", 4.2125, 4.7125),
        ],
        ["Sleep in a cool room", "i.e. below 20 degrees", "It helps a lot"],
    ),
]


@pytest.mark.parametrize("script,words,captions", CASES)
def test_tts_words_give_an_abbreviation_and_its_sentence_one_subtitle(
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
