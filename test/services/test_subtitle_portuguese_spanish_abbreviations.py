from datetime import timedelta

import pytest
from edge_tts import SubMaker
from edge_tts.srt_composer import Subtitle

from app.services import llm, subtitle, voice
from app.utils import utils


@pytest.mark.parametrize("space", ["  ", "\t", "\u00a0", "\u202f"])
def test_nonbreaking_spaces_in_portuguese_and_spanish_abbreviations(space):
    for line in (
        f"O Sr.{space}Silva chegou",
        f"El Sr.{space}García llegó",
        f"Use p.{space}ex. banana",
        f"Usa p. ej.{space}manzana",
        f"Usa p.{space}ej.{space}manzana",
    ):
        assert utils.split_string_by_punctuations(line + ".") == [line]
    assert utils.split_string_by_punctuations(f"Ken Griffey Sr.{space}He smiled.") == [
        "Ken Griffey Sr", "He smiled"
    ]
    assert utils.split_string_by_punctuations("O Sr.\nSilva chegou.") == ["O Sr", "Silva chegou"]


def test_correct_keeps_spanish_title_with_name(tmp_path):
    path = tmp_path / "title.srt"
    path.write_text(
        "1\n00:00:00,000 --> 00:00:00,500\nEl Sr\n\n"
        "2\n00:00:00,500 --> 00:00:02,000\nGarcía llegó\n",
        encoding="utf-8",
    )
    subtitle.correct(str(path), "El Sr.\u202fGarcía llegó.")
    assert subtitle.file_to_subtitles(str(path)) == [
        (1, "00:00:00,000 --> 00:00:02,000", "El Sr.\u202fGarcía llegó")
    ]


@pytest.mark.parametrize(
    "script,lines",
    [
        ("A Sra. Souza e a Dra. Ana saíram.", ["A Sra. Souza e a Dra. Ana saíram"]),
        (
            "A Profa. Rita ligou. A Srta. Júlia não.",
            ["A Profa. Rita ligou", "A Srta. Júlia não"],
        ),
        ("Sto. Antônio e Sta. Rita.", ["Sto. Antônio e Sta. Rita"]),
        ("La Srta. López y la Dña. Ana.", ["La Srta. López y la Dña. Ana"]),
        # "Sr." at the start of a sentence, after an article and after a lowercase word.
        ("O Sr. Silva chegou.", ["O Sr. Silva chegou"]),
        ("El Sr. García y el Sr. Ruiz.", ["El Sr. García y el Sr. Ruiz"]),
        ("Bom dia! Sr. Silva chegou.", ["Bom dia", "Sr. Silva chegou"]),
        ("Oi\nSr. Silva chegou.", ["Oi", "Sr. Silva chegou"]),
        ("Use frutas, p. ex. banana.", ["Use frutas", "p. ex. banana"]),
        ("Usa fruta, p. ej. manzana.", ["Usa fruta", "p. ej. manzana"]),
        ("Use frutas, p.ex. banana.", ["Use frutas", "p.ex. banana"]),
    ],
)
def test_script_split_keeps_an_abbreviation_with_the_words_after_it(script, lines):
    assert utils.split_string_by_punctuations(script) == lines


@pytest.mark.parametrize(
    "script,lines",
    [
        # In English "Sr." stands after a name and can end the sentence.
        ("He met Ken Griffey Sr. He smiled.", ["He met Ken Griffey Sr", "He smiled"]),
        ("I met King, Sr. He smiled.", ["I met King", "Sr", "He smiled"]),
        # At the end of the script the dot ends the line.
        ("Obrigado, Sra.", ["Obrigado", "Sra"]),
        ("Fale com o Sr.", ["Fale com o Sr"]),
        # Words that only end like one of the abbreviations.
        ("Ela mora na Costa. Rita não.", ["Ela mora na Costa", "Rita não"]),
        ("Turn to step p. Exit now.", ["Turn to step p", "Exit now"]),
    ],
)
def test_script_split_still_ends_a_line_where_a_sentence_can_end(script, lines):
    assert utils.split_string_by_punctuations(script) == lines


# Word boundaries Edge TTS (edge-tts 7.3.1) returned for these scripts, with their start and
# end times in seconds.
CASES = [
    # pt-BR-FranciscaNeural
    (
        "A Profa. Rita e a Srta. Júlia moram em Sta. Bárbara. O Sto. Antônio é festejado em junho.",
        [
            ("A", 0.1, 0.2125),
            ("Profa.", 0.225, 0.5625),
            ("Rita", 0.575, 0.9625),
            ("e", 0.975, 1.0375),
            ("a", 1.05, 1.1),
            ("Srta.", 1.1125, 1.675),
            ("Júlia", 1.6875, 2.075),
            ("moram", 2.0875, 2.4875),
            ("em", 2.5, 2.5875),
            ("Sta.", 2.6, 2.9375),
            ("Bárbara", 2.95, 3.5),
            ("O", 3.7625, 3.85),
            ("Sto.", 3.8625, 4.1875),
            ("Antônio", 4.2, 4.65),
            ("é", 4.6625, 4.6875),
            ("festejado", 4.7, 5.3),
            ("em", 5.3125, 5.4),
            ("junho", 5.4125, 5.8375),
        ],
        [
            (
                "00:00:00,100 --> 00:00:03,500",
                "A Profa. Rita e a Srta. Júlia moram em Sta. Bárbara",
            ),
            ("00:00:03,762 --> 00:00:05,838", "O Sto. Antônio é festejado em junho"),
        ],
    ),
    # pt-BR-AntonioNeural
    (
        "Coma uma fruta, p. ex. banana ou maçã. É simples.",
        [
            ("Coma", 0.1, 0.325),
            ("uma", 0.3375, 0.5),
            ("fruta", 0.5125, 0.8875),
            ("p.", 1.125, 1.275),
            ("ex.", 1.2875, 1.4375),
            ("banana", 1.45, 1.9375),
            ("ou", 1.95, 2.025),
            ("maçã", 2.0375, 2.4875),
            ("É", 3.35, 3.4875),
            ("simples", 3.5, 4.1875),
        ],
        [
            ("00:00:00,100 --> 00:00:00,888", "Coma uma fruta"),
            ("00:00:01,125 --> 00:00:02,488", "p. ex. banana ou maçã"),
            ("00:00:03,350 --> 00:00:04,188", "É simples"),
        ],
    ),
    # es-ES-ElviraNeural
    (
        "El Sr. García y la Sra. López hablaron con la Dra. Ruiz. Fue ayer.",
        [
            ("El", 0.1, 0.25),
            ("Sr.", 0.25, 0.6),
            ("García", 0.6, 1.05),
            ("y", 1.05, 1.0875),
            ("la", 1.0875, 1.225),
            ("Sra.", 1.225, 1.625),
            ("López", 1.625, 2.0),
            ("hablaron", 2.0, 2.4),
            ("con", 2.4, 2.5375),
            ("la", 2.5375, 2.6375),
            ("Dra.", 2.6375, 3.0625),
            ("Ruiz", 3.0625, 3.425),
            ("Fue", 4.375, 4.6875),
            ("ayer", 4.6875, 5.0125),
        ],
        [
            (
                "00:00:00,100 --> 00:00:03,425",
                "El Sr. García y la Sra. López hablaron con la Dra. Ruiz",
            ),
            ("00:00:04,375 --> 00:00:05,012", "Fue ayer"),
        ],
    ),
    # es-MX-DaliaNeural
    (
        "Come una fruta, p. ej. una manzana. Es fácil.",
        [
            ("Come", 0.1, 0.35),
            ("una", 0.3625, 0.5875),
            ("fruta", 0.6, 0.975),
            ("p. ej.", 1.2625, 1.875),
            ("una", 1.8875, 2.1375),
            ("manzana", 2.15, 2.7375),
            ("Es", 3.6, 3.825),
            ("fácil", 3.8375, 4.4375),
        ],
        [
            ("00:00:00,100 --> 00:00:00,975", "Come una fruta"),
            ("00:00:01,262 --> 00:00:02,738", "p. ej. una manzana"),
            ("00:00:03,600 --> 00:00:04,438", "Es fácil"),
        ],
    ),
    # en-US-JennyNeural
    (
        "This is the story of Ken Griffey Sr. He played for the Reds.",
        [
            ("This", 0.1, 0.35),
            ("is", 0.3625, 0.4625),
            ("the", 0.475, 0.575),
            ("story", 0.5875, 0.9),
            ("of", 0.9125, 1.0125),
            ("Ken", 1.025, 1.2625),
            ("Griffey", 1.275, 1.6),
            ("Sr.", 1.6125, 2.025),
            ("He", 2.0375, 2.15),
            ("played", 2.1625, 2.45),
            ("for", 2.4625, 2.5875),
            ("the", 2.6, 2.6875),
            ("Reds", 2.7, 3.2375),
        ],
        [
            ("00:00:00,100 --> 00:00:02,025", "This is the story of Ken Griffey Sr"),
            ("00:00:02,038 --> 00:00:03,238", "He played for the Reds"),
        ],
    ),
]


@pytest.mark.parametrize("script,words,captions", CASES)
def test_edge_words_give_an_abbreviation_and_its_words_one_subtitle(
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


@pytest.mark.parametrize(
    "script,title",
    [
        ("A Dra. Ana explica o sono. Veja só.", "A Dra. Ana explica o sono."),
        ("La Sra. López abre la tienda. Mira.", "La Sra. López abre la tienda."),
        ("A Profa. Rita ensina. Aprenda.", "A Profa. Rita ensina."),
        ("La Dña. Ana cocina. Mira.", "La Dña. Ana cocina."),
        # "ésta" only ends like "Sta.", and ends the sentence.
        ("Quiero ésta. Mira.", "Quiero ésta."),
    ],
)
def test_fallback_social_title_keeps_the_name_after_a_title(script, title):
    assert llm._first_social_title_sentence(script) == title
