from datetime import timedelta
from types import SimpleNamespace

import pytest
from edge_tts import SubMaker
from edge_tts.srt_composer import Subtitle

from app.providers.tts.audio import populate_legacy_submaker_with_full_text
from app.services import subtitle, voice
from app.utils import utils

# "The Ottomans changed quickly in the 19th century. Germany lost World War II."
SCRIPT = "Osmanlı 19. yüzyılda hızla değişti. Almanya 2. Dünya Savaşı'nı kaybetti."
LINES = ["Osmanlı 19. yüzyılda hızla değişti", "Almanya 2. Dünya Savaşı'nı kaybetti"]


@pytest.mark.parametrize(
    "line",
    [
        "Yarışı 3. sırada bitirdi",  # finished the race in 3rd place
        "Daire 5. kattadır",  # the flat is on the 5th floor
        "Kitap 3. ve 4. sınıflar içindir",  # the book is for the 3rd and 4th grades
        "Cumhuriyetin 100. yılı kutlandı",  # the 100th year of the Republic was celebrated
        "Osmanlı XIX. yüzyılda değişti",  # in the 19th century, in Roman numerals
        "Roma V. yüzyılda yıkıldı",  # Rome fell in the 5th century
        "Almanya II. Dünya Savaşı'nı kaybetti",  # Germany lost World War II
        "Bu kule 19. yy. sonunda yapıldı",  # built at the end of the 19th c.
        "Roma M.Ö. 753 yılında kuruldu",  # Rome was founded in 753 BC
        "Kent M.Ö. 3. yüzyılda büyüdü",  # the city grew in the 3rd century BC
        # Czech and Norwegian write ordinals the same way.
        "Narodil se 5. května v Praze",
        "Vi feirer 17. mai hvert år",
    ],
)
def test_script_split_keeps_an_ordinal_number_in_its_sentence(line):
    assert utils.split_string_by_punctuations(line + ".") == [line]


@pytest.mark.parametrize("space", ["  ", "\t", "\u00a0", "\u202f"])
def test_script_split_keeps_an_ordinal_number_before_any_space(space):
    for line in (f"Osmanlı 19.{space}yüzyılda", f"Almanya 2.{space}Dünya{space}Savaşı"):
        assert utils.split_string_by_punctuations(line + ".") == [line]


@pytest.mark.parametrize(
    "script,lines",
    [
        # Before a capital letter a number can end its sentence.
        ("Yıl 2024. Sonra savaş bitti.", ["Yıl 2024", "Sonra savaş bitti"]),
        ("Puanı 10. Sonra güldü.", ["Puanı 10", "Sonra güldü"]),
        ("Puanı 10. Dünya rekoru kırıldı.", ["Puanı 10", "Dünya rekoru kırıldı"]),
        ("He won World War II. Then he left.", ["He won World War II", "Then he left"]),
        ("It sold 5. iPhone sales rose.", ["It sold 5", "iPhone sales rose"]),
        ("I picked plan V. then we left.", ["I picked plan V", "then we left"]),
        ("He left in 1999. then he died.", ["He left in 1999", "then he died"]),
        ("3. 2. 1. go!", ["3", "2", "1", "go"]),
        ("Version 2.5. then 3.", ["Version 2.5", "then 3"]),
        ("Osmanlı 19.\nyüzyılda", ["Osmanlı 19", "yüzyılda"]),
        ("यह 19. फिर वह गया.", ["यह 19", "फिर वह गया"]),
    ],
)
def test_script_split_still_ends_a_line_after_a_number(script, lines):
    assert utils.split_string_by_punctuations(script) == lines


@pytest.mark.parametrize(
    "words",
    [
        "Osmanlı|19|yüzyılda|hızla|değişti|Almanya|2|Dünya|Savaşı'nı|kaybetti",
        # A voice can also return the number and the next word as one. This passed before.
        "Osmanlı|19. yüzyılda|hızla|değişti|Almanya|2. Dünya|Savaşı'nı|kaybetti",
    ],
)
def test_edge_words_give_a_turkish_ordinal_and_its_sentence_one_subtitle(tmp_path, words):
    sub_maker = SubMaker()
    sub_maker.cues = [
        Subtitle(i + 1, timedelta(seconds=i), timedelta(seconds=i + 1), word)
        for i, word in enumerate(words.split("|"))
    ]
    path = tmp_path / "turkish.srt"

    voice.create_subtitle(sub_maker, SCRIPT, str(path))

    assert [text for _, _, text in subtitle.file_to_subtitles(str(path))] == LINES


def test_a_voice_without_word_times_keeps_a_turkish_ordinal_in_one_subtitle(tmp_path):
    sub_maker = populate_legacy_submaker_with_full_text(SubMaker(), SCRIPT, 8.0)
    path = tmp_path / "turkish.srt"

    voice.create_subtitle(sub_maker, SCRIPT, str(path))

    assert [text for _, _, text in subtitle.file_to_subtitles(str(path))] == LINES


def test_whisper_keeps_a_turkish_ordinal_in_one_subtitle(tmp_path, monkeypatch):
    words = [
        SimpleNamespace(word=f" {word}", start=i * 0.5, end=i * 0.5 + 0.5)
        for i, word in enumerate(SCRIPT.split())
    ]
    segment = SimpleNamespace(words=words, text=SCRIPT, start=0.0, end=words[-1].end)
    info = SimpleNamespace(language="tr", language_probability=1.0)
    model = SimpleNamespace(transcribe=lambda *args, **kwargs: ([segment], info))
    monkeypatch.setattr(subtitle, "model", model)
    path = tmp_path / "turkish.srt"

    subtitle.create("turkish.wav", str(path))
    subtitle.correct(str(path), SCRIPT)

    assert [text for _, _, text in subtitle.file_to_subtitles(str(path))] == LINES
