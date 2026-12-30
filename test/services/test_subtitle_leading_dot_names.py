from datetime import timedelta

import pytest
from edge_tts import SubMaker
from edge_tts.srt_composer import Subtitle

from app.services import subtitle, voice
from app.utils import utils


@pytest.mark.parametrize(
    "script,lines",
    [
        ("We use C# and .NET today.", ["We use C# and .NET today"]),
        (".NET 10 is out. Try it.", [".NET 10 is out", "Try it"]),
        ("Rename the .env file.", ["Rename the .env file"]),
        ("Export it (.mp4 or '.gif').", ["Export it (.mp4 or '.gif')"]),
        ("Learn .Net now.", ["Learn .Net now"]),
    ],
)
def test_script_split_keeps_the_dot_that_starts_a_name(script, lines):
    assert utils.split_string_by_punctuations(script) == lines


@pytest.mark.parametrize(
    "script,lines",
    [
        ("It is done .Now we rest.", ["It is done", "Now we rest"]),
        ("It is done .I am tired.", ["It is done", "I am tired"]),
        ("Wait ...and see.", ["Wait", "and see"]),
    ],
)
def test_script_split_still_ends_a_sentence_at_a_dot_after_a_space(script, lines):
    assert utils.split_string_by_punctuations(script) == lines


# Words and times as Edge TTS returns them for en-US-AriaNeural.
CASES = [
    (
        "We use C# and .NET today.",
        [("We", 0.1, 0.275), ("use", 0.2875, 0.5375), ("C#", 0.55, 1.05), ("and", 1.0625, 1.15),
         (".NET", 1.1625, 1.6), ("today", 1.6125, 2.0875)],
        ["We use C# and .NET today"],
    ),
    (
        "Put your keys in the .env file.",
        [("Put", 0.1, 0.312), ("your", 0.325, 0.488), ("keys", 0.5, 0.825), ("in", 0.8375, 0.9),
         ("the", 0.9125, 1.0), (".", 1.0125, 1.275), ("env", 1.2875, 1.65), ("file", 1.6625, 2.0875)],
        ["Put your keys in the .env file"],
    ),
]


@pytest.mark.parametrize("script,words,captions", CASES)
def test_tts_words_give_a_name_with_a_leading_dot_and_its_sentence_one_subtitle(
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
