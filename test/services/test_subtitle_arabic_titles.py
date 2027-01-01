from types import SimpleNamespace

import pytest

from app.services import subtitle
from app.utils import utils


@pytest.mark.parametrize(
    "script,lines",
    [
        ("قال د. أحمد إن الموعد غدًا.", ["قال د. أحمد إن الموعد غدًا"]),
        ("أ. د. ليلى هنا. هل نبدأ؟", ["أ. د. ليلى هنا", "هل نبدأ"]),
        ("قابلت أ.د.\u00a0مريم.", ["قابلت أ.د.\u00a0مريم"]),
        ("عاد خالد. ذهب أحمد.", ["عاد خالد", "ذهب أحمد"]),
        ("نقص فيتامين د. كيف نعالجه؟", ["نقص فيتامين د", "كيف نعالجه"]),
        ("الخيار د. ١٠ دقائق.", ["الخيار د", "١٠ دقائق"]),
        ("د.\nأحمد هنا.", ["د", "أحمد هنا"]),
    ],
)
def test_arabic_titles_before_names(script, lines):
    assert utils.split_string_by_punctuations(script) == lines


def test_whisper_keeps_arabic_title_and_name_in_the_same_cue(tmp_path, monkeypatch):
    words = [
        SimpleNamespace(start=0.0, end=0.2, word="د."),
        SimpleNamespace(start=0.2, end=0.6, word=" أحمد"),
        SimpleNamespace(start=0.6, end=1.0, word=" هنا."),
        SimpleNamespace(start=1.2, end=1.8, word=" نبدأ؟"),
    ]
    segment = SimpleNamespace(start=0.0, end=1.8, words=words)
    info = SimpleNamespace(language="ar", language_probability=0.99)
    model = SimpleNamespace(transcribe=lambda *args, **kwargs: ([segment], info))
    monkeypatch.setattr(subtitle, "model", model)
    monkeypatch.setattr(subtitle, "WhisperModel", object())

    output = str(tmp_path / "titles.srt")
    subtitle.create("audio.mp3", output)
    assert subtitle.file_to_subtitles(output) == [
        (1, "00:00:00,000 --> 00:00:01,000", "د. أحمد هنا"),
        (2, "00:00:01,200 --> 00:00:01,800", "نبدأ"),
    ]
