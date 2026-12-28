import unicodedata
from datetime import timedelta

import pytest
from edge_tts import SubMaker
from edge_tts.srt_composer import Subtitle

from app.providers.tts.audio import populate_legacy_submaker_with_full_text
from app.services import llm, subtitle, voice
from app.utils import utils


@pytest.mark.parametrize(
    "script,lines",
    [
        ("Im 16. Jahrhundert kam Kakao.", ["Im 16. Jahrhundert kam Kakao"]),
        ("Ende des 9. Jahrhunderts.", ["Ende des 9. Jahrhunderts"]),
        ("Im 18. und 19. Jahrhundert.", ["Im 18. und 19. Jahrhundert"]),
        ("Iss Obst, z. B. Äpfel.", ["Iss Obst", "z. B. Äpfel"]),
        ("Iss Obst (z.B. Äpfel).", ["Iss Obst (z.B. Äpfel)"]),
        # Word processors and web pages set a non-breaking space inside "z. B.".
        ("Iss Obst, z.\u00a0B. Äpfel.", ["Iss Obst", "z.\u00a0B. Äpfel"]),
        ("Er kommt bald, d. h. am Montag.", ["Er kommt bald", "d. h. am Montag"]),
        ("Das kostet ca. 50 Euro.", ["Das kostet ca. 50 Euro"]),
        ("Im Jahr 2019 ca. 360 Millionen Euro.", ["Im Jahr 2019 ca. 360 Millionen Euro"]),
        ("Es gab 2019 ca. 591.600 Personen.", ["Es gab 2019 ca. 591.600 Personen"]),
        ("Nimm 2 ca. 50 cm lange Stäbe.", ["Nimm 2 ca. 50 cm lange Stäbe"]),
        ("Iss mehr Obst, z. B. ca. 50 Gramm.", ["Iss mehr Obst", "z. B. ca. 50 Gramm"]),
        ("Ca. 50 km weiter.", ["Ca. 50 km weiter"]),
        ("Platz Nr. 5 ist frei.", ["Platz Nr. 5 ist frei"]),
        ("Am 3. Oktober 1990. Und dann?", ["Am 3. Oktober 1990", "Und dann"]),
        ("Am Montag, 3. März.", ["Am Montag", "3. März"]),
        ("Vom 1. Mai bis zum 9. Juni.", ["Vom 1. Mai bis zum 9. Juni"]),
    ],
)
def test_script_split_keeps_german_abbreviations_and_ordinals_in_one_line(script, lines):
    assert utils.split_string_by_punctuations(script) == lines


@pytest.mark.parametrize(
    "script,lines",
    [
        ("Das war Platz 3. Danach kam er.", ["Das war Platz 3", "Danach kam er"]),
        ("Er wurde 18. Mai war sein Monat.", ["Er wurde 18", "Mai war sein Monat"]),
        ("I am 5. August was hot.", ["I am 5", "August was hot"]),
        ("Das war 1900. Jahrhunderte vergingen.", ["Das war 1900", "Jahrhunderte vergingen"]),
        ("Er rief die Nr. Fünf Leute kamen.", ["Er rief die Nr", "Fünf Leute kamen"]),
        ("i am 5. August was hot.", ["i am 5", "August was hot"]),
        # In Vietnamese "ca" is a case or a song and can end a sentence before a number.
        ("Hôm nay có 5 ca. 2 ca COVID-19.", ["Hôm nay có 5 ca", "2 ca COVID-19"]),
        ("Hôm nay có 1000 ca. 2 ca COVID-19.", ["Hôm nay có 1000 ca", "2 ca COVID-19"]),
        ("Hôm nay có hai ca. 20 người khỏi.", ["Hôm nay có hai ca", "20 người khỏi"]),
        ("Bà hát dân ca. 20 năm sau bà vẫn hát.", ["Bà hát dân ca", "20 năm sau bà vẫn hát"]),
        ("Có 5 ca. 20 người khỏi.", ["Có 5 ca", "20 người khỏi"]),
        ("Hôm nay có hai ca. 2 ca COVID-19.", ["Hôm nay có hai ca", "2 ca COVID-19"]),
        ("Hôm nay có 5\u00a0 ca. 2 ca COVID-19.", ["Hôm nay có 5\u00a0 ca", "2 ca COVID-19"]),
        ("Hôm nay có (5) ca. 2 ca COVID-19.", ["Hôm nay có (5) ca", "2 ca COVID-19"]),
        ("3. 2. 1. Los!", ["3", "2", "1", "Los"]),
    ],
)
def test_script_split_still_ends_a_line_where_a_sentence_can_end(script, lines):
    assert utils.split_string_by_punctuations(script) == lines


def test_vietnamese_with_separate_accents_still_ends_a_line_after_ca():
    script = unicodedata.normalize("NFD", "Có hai ca. 2 ca COVID-19.")
    first = unicodedata.normalize("NFD", "Có hai ca")

    assert utils.split_string_by_punctuations(script) == [first, "2 ca COVID-19"]
    assert llm._first_social_title_sentence(script) == first + "."


def test_ca_is_german_only_in_a_script_without_vietnamese_letters():
    letters = "àáâãèéêìíĩòóôõùúũýăđơưạảấầẩẫậắằẳẵặẹẻẽếềểễệỉịọỏốồổỗộớờởỡợụủứừửữựỳỵỷỹ"
    for letter in letters + letters.upper():
        assert not utils.find_german_dots(f"5 ca. 2 ca. {letter}")
    for letter in "äöüßÄÖÜẞ":
        assert utils.find_german_dots(f"{letter} ca. 2") == {4}


# Word boundaries de-DE-KatjaNeural (edge-tts) returned for these scripts, with their start
# and end times in seconds.
CASES = [
    (
        "Im 18. und 19. Jahrhundert wuchs Berlin schnell. Heute auch.",
        [
            ("Im 18.", 0.1, 1.2125),
            ("und", 1.225, 1.5125),
            ("19. Jahrhundert", 1.525, 2.875),
            ("wuchs", 2.8875, 3.2125),
            ("Berlin", 3.225, 3.6625),
            ("schnell", 3.675, 4.1),
            ("Heute", 4.9625, 5.425),
            ("auch", 5.4375, 5.85),
        ],
        [
            ("00:00:00,100 --> 00:00:04,100", "Im 18. und 19. Jahrhundert wuchs Berlin schnell"),
            ("00:00:04,962 --> 00:00:05,850", "Heute auch"),
        ],
    ),
    (
        "Iss mehr Obst, z. B. Äpfel oder Birnen.",
        [
            ("Iss", 0.1, 0.8375),
            ("mehr", 0.85, 1.15),
            ("Obst", 1.1625, 1.6125),
            ("z. B.", 1.875, 2.625),
            ("Äpfel", 2.6375, 3.0625),
            ("oder", 3.075, 3.35),
            ("Birnen", 3.3625, 3.9),
        ],
        [
            ("00:00:00,100 --> 00:00:01,612", "Iss mehr Obst"),
            ("00:00:01,875 --> 00:00:03,900", "z. B. Äpfel oder Birnen"),
        ],
    ),
]


@pytest.mark.parametrize("script,words,captions", CASES)
def test_edge_words_give_german_abbreviations_and_ordinals_one_subtitle(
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

    items = subtitle.file_to_subtitles(str(subtitle_file))
    assert [(timing, text) for _, timing, text in items] == captions


def test_a_voice_without_word_times_gives_a_german_date_one_subtitle(tmp_path):
    script = "Am 3. Oktober 1990 kam die Einheit. Das war ein Mittwoch."
    subtitle_file = tmp_path / "subtitle.srt"
    sub_maker = populate_legacy_submaker_with_full_text(SubMaker(), script, 4.0)

    voice.create_subtitle(sub_maker, script, str(subtitle_file))

    items = subtitle.file_to_subtitles(str(subtitle_file))
    assert [text for _, _, text in items] == [
        "Am 3. Oktober 1990 kam die Einheit",
        "Das war ein Mittwoch",
    ]


@pytest.mark.parametrize(
    "script,title",
    [
        ("Im 19. Jahrhundert wuchs Berlin. Mehr dazu.", "Im 19. Jahrhundert wuchs Berlin."),
        ("Iss Obst, z. B. Äpfel. Es hilft.", "Iss Obst, z. B. Äpfel."),
        ("Das kostet ca. 50 Euro. Mehr nicht.", "Das kostet ca. 50 Euro."),
        ("Er wurde 18. Mai war sein Monat.", "Er wurde 18."),
        ("Hôm nay có 5 ca. 2 ca COVID-19.", "Hôm nay có 5 ca."),
        ("Hôm nay có 1000 ca. 2 ca COVID-19.", "Hôm nay có 1000 ca."),
        ("Im Jahr 2019 ca. 360 Millionen Euro. Mehr nicht.", "Im Jahr 2019 ca. 360 Millionen Euro."),
        ("Hôm nay có hai ca. 20 người khỏi.", "Hôm nay có hai ca."),
        ("Hôm nay có hai ca. 2 ca COVID-19.", "Hôm nay có hai ca."),
    ],
)
def test_fallback_social_title_keeps_german_abbreviations_and_ordinals(script, title):
    assert llm._first_social_title_sentence(script) == title
