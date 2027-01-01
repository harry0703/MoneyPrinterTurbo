from datetime import timedelta

import pytest
from edge_tts import SubMaker
from edge_tts.srt_composer import Subtitle

from app.services import subtitle, voice
from app.utils import utils


@pytest.mark.parametrize(
    "script,lines",
    [
        ("Los EE. UU. ganaron el partido.", ["Los EE. UU. ganaron el partido"]),
        ("El área de RR. HH. contrata gente.", ["El área de RR. HH. contrata gente"]),
        ("Las FF. AA. y los JJ. OO. de 1992.", ["Las FF. AA. y los JJ. OO. de 1992"]),
        ("Viajó a EE. UU., México y Cuba.", ["Viajó a EE. UU", "México y Cuba"]),
        ("El comercio EE. UU.-China creció.", ["El comercio EE. UU.-China creció"]),
        ("En el año 44 a. C. murió César.", ["En el año 44 a. C. murió César"]),
        ("En el 44 a. de C. murió César.", ["En el 44 a. de C. murió César"]),
        ("Vivió en el siglo I d. C. y fue rey.", ["Vivió en el siglo I d. C. y fue rey"]),
        ("Surgió en el segundo milenio a. C. en Asia.", ["Surgió en el segundo milenio a. C. en Asia"]),
        ("Hace 3 mil años a. C. ya existía.", ["Hace 3 mil años a. C. ya existía"]),
    ],
)
def test_script_split_keeps_a_two_part_abbreviation_in_its_sentence(script, lines):
    assert utils.split_string_by_punctuations(script) == lines


@pytest.mark.parametrize("space", ["  ", "\t", "\u00a0", "\u202f"])
def test_nonbreaking_spaces_in_two_part_abbreviations(space):
    for line in (f"Los EE.{space}UU.{space}ganaron", f"El 44{space}a.{space}C.{space}murió"):
        assert utils.split_string_by_punctuations(line + ".") == [line]


@pytest.mark.parametrize(
    "script,lines",
    [
        # Before a capital letter and at the end of the script the last dot ends the line.
        ("Vive en EE. UU. Trabaja en casa.", ["Vive en EE. UU", "Trabaja en casa"]),
        ("Vive en EE. UU.", ["Vive en EE. UU"]),
        ("Murió en el 44 a. C. Era cónsul.", ["Murió en el 44 a. C", "Era cónsul"]),
        ("Vive en EE.\nUU. es grande.", ["Vive en EE", "UU", "es grande"]),
        # Only pairs of doubled capitals, and "a. C." and "d. C." after a year or a century.
        ("Usa pilas AA. Son baratas.", ["Usa pilas AA", "Son baratas"]),
        ("Compra la talla XL. LL es otra.", ["Compra la talla XL", "LL es otra"]),
        ("Elige la opción a. C. no sirve.", ["Elige la opción a", "C", "no sirve"]),
    ],
)
def test_script_split_still_ends_a_line_where_a_sentence_can_end(script, lines):
    assert utils.split_string_by_punctuations(script) == lines


# The second script also passes without the rule: it guards the split before a new sentence.
# Word boundaries Edge TTS (edge-tts 7.3.1) returned for these scripts, with their start and end
# times in seconds.
CASES = [
    # es-ES-ElviraNeural
    (
        "Los EE. UU. ganaron el partido. Fue ayer.",
        [
            ("Los", 0.1, 0.3625),
            ("EE. UU.", 0.3625, 1.2625),
            ("ganaron", 1.2625, 1.7125),
            ("el", 1.7125, 1.8125),
            ("partido", 1.8125, 2.275),
            ("Fue", 3.25, 3.5625),
            ("ayer", 3.5625, 3.8875),
        ],
        [
            ("00:00:00,100 --> 00:00:02,275", "Los EE. UU. ganaron el partido"),
            ("00:00:03,250 --> 00:00:03,888", "Fue ayer"),
        ],
    ),
    # es-MX-DaliaNeural
    (
        "Vive en EE. UU. Trabaja en casa.",
        [
            ("Vive", 0.1, 0.4875),
            ("en", 0.5, 0.6),
            ("EE. UU.", 0.6125, 1.7125),
            ("Trabaja", 2.5875, 3.0625),
            ("en", 3.075, 3.1875),
            ("casa", 3.2, 3.6375),
        ],
        [
            ("00:00:00,100 --> 00:00:01,712", "Vive en EE. UU"),
            ("00:00:02,588 --> 00:00:03,638", "Trabaja en casa"),
        ],
    ),
    # es-ES-ElviraNeural
    (
        "En el año 44 a. C. murió César.",
        [
            ("En", 0.1, 0.2375),
            ("el", 0.2375, 0.3875),
            ("año", 0.3875, 0.5875),
            ("44 a. C.", 0.5875, 2.175),
            ("murió", 2.175, 2.5),
            ("César", 2.5, 2.9125),
        ],
        [("00:00:00,100 --> 00:00:02,912", "En el año 44 a. C. murió César")],
    ),
]


@pytest.mark.parametrize("script,words,captions", CASES)
def test_edge_words_give_an_abbreviation_and_its_sentence_one_subtitle(
    tmp_path, script, words, captions
):
    sub_maker = SubMaker()
    sub_maker.cues = [
        Subtitle(index, timedelta(seconds=start), timedelta(seconds=end), word)
        for index, (word, start, end) in enumerate(words, 1)
    ]
    path = tmp_path / "spanish.srt"

    voice.create_subtitle(sub_maker, script, str(path))

    assert [(timing, text) for _, timing, text in subtitle.file_to_subtitles(str(path))] == captions
