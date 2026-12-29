from datetime import timedelta

import pytest
from edge_tts import SubMaker
from edge_tts.srt_composer import Subtitle

from app.services import voice
from app.utils import utils


@pytest.mark.parametrize(
    "script,lines",
    [
        (
            "J. K. Rowling wrote Harry Potter. It sold millions of copies.",
            ["J. K. Rowling wrote Harry Potter", "It sold millions of copies"],
        ),
        (
            "The books by George R. R. Martin became a hit show. Fans loved it.",
            ["The books by George R. R. Martin became a hit show", "Fans loved it"],
        ),
        (
            "А. С. Пушкин написал этот роман. Его читают до сих пор.",
            ["А. С. Пушкин написал этот роман", "Его читают до сих пор"],
        ),
        # Initials without a space between them, at the start of a sentence.
        (
            "J.K. Rowling wrote it. C.S. Lewis did not. J.R.R. Tolkien read it.",
            ["J.K. Rowling wrote it", "C.S. Lewis did not", "J.R.R. Tolkien read it"],
        ),
        # One initial at the start of a line, also as the letter of a quiz answer.
        (
            "J. Robert Oppenheimer led it. It took years.",
            ["J. Robert Oppenheimer led it", "It took years"],
        ),
        ("He led it.\n  J. Robert Oppenheimer", ["He led it", "J. Robert Oppenheimer"]),
        ("Which city is it?\nA. Paris\nB. London", ["Which city is it", "A. Paris", "B. London"]),
    ],
)
def test_script_split_keeps_initials_with_the_name_after_them(script, lines):
    assert utils.split_string_by_punctuations(script) == lines


@pytest.mark.parametrize(
    "script,lines",
    [
        # One letter can end a sentence, and so can an abbreviation such as "U.S.".
        ("This is plan B. We go now.", ["This is plan B", "We go now"]),
        ("Eat fruit with vitamin C. It helps.", ["Eat fruit with vitamin C", "It helps"]),
        ("a. first\nB. second", ["a", "first", "B", "second"]),
        ("She moved to the U.S. He stayed.", ["She moved to the U.S", "He stayed"]),
        ("U.S. He stayed.", ["U.S", "He stayed"]),
        ("Where? U.S.A. She left. L.A. We stayed.", ["Where", "U.S.A", "She left", "L.A", "We stayed"]),
        ("A.M. or P.M.? P.M. We open late.", ["A.M. or P.M", "P.M", "We open late"]),
        ("R.S.V.P. We need a number.", ["R.S.V.P", "We need a number"]),
        # Initials need a name after them, on the same line.
        ("Pick a. b. or c.", ["Pick a", "b", "or c"]),
        ("Written by J. K.\nRead by Anna.", ["Written by J", "K", "Read by Anna"]),
    ],
)
def test_script_split_still_ends_a_line_where_a_sentence_can_end(script, lines):
    assert utils.split_string_by_punctuations(script) == lines


def test_edge_words_give_initials_and_their_name_one_subtitle(tmp_path):
    # Word boundaries Edge TTS returned for this script with en-US-JennyNeural.
    words = [
        ("J", 0.1, 0.3875),
        ("K", 0.4125, 0.7375),
        ("Rowling", 0.75, 1.1375),
        ("wrote", 1.15, 1.375),
        ("Harry", 1.3875, 1.65),
        ("Potter", 1.6625, 2.2),
        ("It", 3.0625, 3.225),
        ("sold", 3.2375, 3.5125),
        ("millions", 3.525, 3.925),
        ("of", 3.9375, 4.025),
        ("copies", 4.0375, 4.75),
    ]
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

    voice.create_subtitle(
        sub_maker,
        "J. K. Rowling wrote Harry Potter. It sold millions of copies.",
        str(subtitle_file),
    )

    assert subtitle_file.read_text(encoding="utf-8") == (
        "1\n00:00:00,100 --> 00:00:02,200\nJ. K. Rowling wrote Harry Potter\n\n"
        "2\n00:00:03,062 --> 00:00:04,750\nIt sold millions of copies\n\n"
    )
