"""Whisper captions end where a script line ends, not at every punctuation mark."""

import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import pytest


sys.path.insert(0, str(Path(__file__).parent.parent.parent))

from app.services import subtitle


def _transcribe(tmp_path, words, word_level=False):
    """Return the captions that create() writes for one segment, one second a word."""
    segment = SimpleNamespace(
        start=0.0,
        end=float(len(words)),
        text="".join(words),
        words=[
            SimpleNamespace(word=word, start=float(i), end=float(i + 1))
            for i, word in enumerate(words)
        ],
    )
    info = SimpleNamespace(language="en", language_probability=0.99)
    fake_model = SimpleNamespace(transcribe=lambda *_args, **_kwargs: ([segment], info))
    subtitle_file = tmp_path / "subtitle.srt"
    with (
        patch.object(subtitle, "model", fake_model),
        patch.object(subtitle, "WhisperModel", object()),
    ):
        subtitle.create("audio.mp3", str(subtitle_file), word_level=word_level)
    return subtitle.file_to_subtitles(str(subtitle_file))


# The words are split as faster-whisper splits them: "U.S." is " U" and ".S.", and in
# Chinese and Japanese the digits after a dot, comma or colon are a word of their own.
@pytest.mark.parametrize(
    "words, captions",
    [
        ([" Dr.", " Smith", " arrived.", " He", " smiled."], ["Dr. Smith arrived", "He smiled"]),
        ([" The", " U", ".S.", " economy", " grew."], ["The U.S. economy grew"]),
        ([" We", " open", " at", " 9", " a", ".m.", " sharp."], ["We open at 9 a.m. sharp"]),
        ([" Python", " vs.", " Go."], ["Python vs. Go"]),
        ([" By", " George", " R.", " R.", " Martin."], ["By George R. R. Martin"]),
        ([" El", " Sr.", " García", " llegó."], ["El Sr. García llegó"]),
        (["圆", "周", "率", "是", "3.", "14，", "对", "吗？"], ["圆周率是3.14", "对吗"]),
        (["价", "格", "是", "1,", "000", "元。"], ["价格是1,000元"]),
        (["会", "議", "は", "10：", "30", "に", "始", "ま", "る。"], ["会議は10：30に始まる"]),
    ],
)
def test_punctuation_inside_a_sentence_ends_no_caption(tmp_path, words, captions):
    assert [item[2] for item in _transcribe(tmp_path, words)] == captions


@pytest.mark.parametrize(
    "words, captions",
    [
        ([" She", " left", " the", " U", ".S.", " He", " stayed."], ["She left the U.S", "He stayed"]),
        ([" This", " is", " plan", " B.", " We", " go."], ["This is plan B", "We go"]),
        ([" I", " have", " 3.", " You", " have", " 4."], ["I have 3", "You have 4"]),
        (["我", "有", "3，", "你", "有", "4。"], ["我有3", "你有4"]),
        # The end of a segment ends the caption, also after a title.
        ([" Ask", " Dr."], ["Ask Dr"]),
        # The quotation began in the segment before this one.
        ([" Come", " back.\"", " Then", " he", " left."], ['Come back."', "Then he left"]),
        # French sets the closing guillemet apart, so it is a word of its own.
        ([" «", " Pas", " de", " panique.", " »", " Il", " part."], ["« Pas de panique. »", "Il part"]),
    ],
)
def test_punctuation_after_a_sentence_still_ends_the_caption(tmp_path, words, captions):
    assert [item[2] for item in _transcribe(tmp_path, words)] == captions


def test_caption_with_an_abbreviation_lasts_as_long_as_its_words(tmp_path):
    items = _transcribe(tmp_path, [" Dr.", " Smith", " arrived.", " He", " smiled."])

    assert [item[1] for item in items] == [
        "00:00:00,000 --> 00:00:03,000",
        "00:00:03,000 --> 00:00:05,000",
    ]


def test_word_by_word_captions_keep_one_word_each(tmp_path):
    items = _transcribe(tmp_path, [" Dr.", " Smith", " arrived."], word_level=True)

    assert [item[2] for item in items] == ["Dr.", "Smith", "arrived."]
