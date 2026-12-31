from datetime import timedelta

import pytest
from edge_tts import SubMaker
from edge_tts.srt_composer import Subtitle

from app.services import subtitle, voice
from app.utils import utils


@pytest.mark.parametrize(
    "script,lines",
    [
        (
            "Il Sig. Rossi è arrivato. Tutti lo salutano.",
            ["Il Sig. Rossi è arrivato", "Tutti lo salutano"],
        ),
        ("I Sigg. Rossi e Verdi abitano qui.", ["I Sigg. Rossi e Verdi abitano qui"]),
        ("Buongiorno, Dott. Bianchi!", ["Buongiorno", "Dott. Bianchi"]),
        ("L'Avv. Greco ha vinto la causa.", ["L'Avv. Greco ha vinto la causa"]),
        ("Il ponte è dell'Ing. Ferrari.", ["Il ponte è dell'Ing. Ferrari"]),
    ],
)
def test_script_split_keeps_an_italian_title_with_the_name_after_it(script, lines):
    assert utils.split_string_by_punctuations(script) == lines


@pytest.mark.parametrize(
    "script,lines",
    [
        # At the end of the script the dot ends the line.
        ("Grazie, Dott.", ["Grazie", "Dott"]),
        # Lowercase "sig." ends sentences in Swedish and Danish.
        ("Han lär sig. Hon läser.", ["Han lär sig", "Hon läser"]),
        # The dot of a feminine title is inside the word.
        (
            "La Sig.ra Verdi e la Dott.ssa Neri sono amiche.",
            ["La Sig.ra Verdi e la Dott.ssa Neri sono amiche"],
        ),
    ],
)
def test_script_split_keeps_other_lines_as_they_were(script, lines):
    assert utils.split_string_by_punctuations(script) == lines


# Word boundaries Edge TTS (edge-tts 7.3.1) returned for these scripts with it-IT-DiegoNeural,
# with their start and end times in seconds.
CASES = [
    (
        "Il Dott. Bianchi e il Sig. Rossi parlano di sonno. Dormire bene aiuta.",
        [
            ("Il", 0.1, 0.2875),
            ("Dott.", 0.3, 0.7125),
            ("Bianchi", 0.725, 1.2375),
            ("e", 1.25, 1.275),
            ("il", 1.2875, 1.3625),
            ("Sig.", 1.375, 1.8125),
            ("Rossi", 1.825, 2.1625),
            ("parlano", 2.175, 2.6125),
            ("di", 2.625, 2.7375),
            ("sonno", 2.75, 3.275),
            ("Dormire", 4.15, 4.6875),
            ("bene", 4.7, 4.975),
            ("aiuta", 4.9875, 5.55),
        ],
        [
            (
                "00:00:00,100 --> 00:00:03,275",
                "Il Dott. Bianchi e il Sig. Rossi parlano di sonno",
            ),
            ("00:00:04,150 --> 00:00:05,550", "Dormire bene aiuta"),
        ],
    ),
    # Edge returns "L'Avv." and "l'Ing." without their dots.
    (
        "L'Avv. Greco e l'Ing. Ferrari aprono un ufficio. I Sigg. Conti arrivano dopo.",
        [
            ("L'Avv", 0.1, 1.1),
            ("Greco", 1.9625, 2.425),
            ("e", 2.4375, 2.4625),
            ("l'Ing", 2.475, 3.2625),
            ("Ferrari", 4.15, 4.675),
            ("aprono", 4.6875, 5.0125),
            ("un", 5.025, 5.1125),
            ("ufficio", 5.125, 5.775),
            ("I", 6.65, 6.8375),
            ("Sigg.", 6.85, 7.2875),
            ("Conti", 7.3, 7.6375),
            ("arrivano", 7.65, 8.0625),
            ("dopo", 8.075, 8.575),
        ],
        [
            (
                "00:00:00,100 --> 00:00:05,775",
                "L'Avv. Greco e l'Ing. Ferrari aprono un ufficio",
            ),
            ("00:00:06,650 --> 00:00:08,575", "I Sigg. Conti arrivano dopo"),
        ],
    ),
]


@pytest.mark.parametrize("script,words,captions", CASES)
def test_edge_words_give_an_italian_title_and_its_name_one_subtitle(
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
