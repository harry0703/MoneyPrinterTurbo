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
            "Presiden Ir. Soekarno berpidato. Semua diam.",
            ["Presiden Ir. Soekarno berpidato", "Semua diam"],
        ),
        ("Drs. Mohammad Hatta hadir.", ["Drs. Mohammad Hatta hadir"]),
        ("Surat ini untuk Bpk. Ahmad.", ["Surat ini untuk Bpk. Ahmad"]),
        ("Tn. Budi dan Ny. Siti datang.", ["Tn. Budi dan Ny. Siti datang"]),
        ("Hj. Aminah dan Sdr. Andi setuju.", ["Hj. Aminah dan Sdr. Andi setuju"]),
        (
            "Tokonya di Jl. Sudirman, dekat Jln. Merdeka.",
            ["Tokonya di Jl. Sudirman", "dekat Jln. Merdeka"],
        ),
        ("Harganya Rp. 10.000 saja.", ["Harganya Rp. 10.000 saja"]),
        ("Gajinya Rp. 5,5 juta sebulan.", ["Gajinya Rp. 5,5 juta sebulan"]),
    ],
)
def test_script_split_keeps_an_indonesian_abbreviation_with_what_follows(script, lines):
    assert utils.split_string_by_punctuations(script) == lines


@pytest.mark.parametrize(
    "script,lines",
    [
        # "Rp." only stands before an amount.
        ("Simbolnya Rp. Mudah diingat.", ["Simbolnya Rp", "Mudah diingat"]),
        # Lowercase "ny." and "ir." end sentences in Danish and Spanish.
        ("Min cykel er ny. Den er rød.", ["Min cykel er ny", "Den er rød"]),
        ("No quiero ir. Me quedo.", ["No quiero ir", "Me quedo"]),
    ],
)
def test_script_split_keeps_other_lines_as_they_were(script, lines):
    assert utils.split_string_by_punctuations(script) == lines


# Word boundaries Edge TTS (edge-tts 7.3.1) returned for these scripts with id-ID-GadisNeural,
# with their start and end times in seconds.
CASES = [
    (
        "Ir. Soekarno dan Drs. Mohammad Hatta memimpin negara ini. Mereka sangat dihormati.",
        [
            ("Ir.", 0.1, 0.6875),
            ("Soekarno", 0.6875, 1.25),
            ("dan", 1.25, 1.45),
            ("Drs.", 1.45, 2.025),
            ("Mohammad", 2.025, 2.525),
            ("Hatta", 2.525, 3.025),
            ("memimpin", 3.025, 3.625),
            ("negara", 3.625, 4.0125),
            ("ini", 4.0125, 4.525),
            ("Mereka", 5.3625, 5.8625),
            ("sangat", 5.8625, 6.3875),
            ("dihormati", 6.3875, 7.3375),
        ],
        [
            (
                "00:00:00,100 --> 00:00:04,525",
                "Ir. Soekarno dan Drs. Mohammad Hatta memimpin negara ini",
            ),
            ("00:00:05,362 --> 00:00:07,338", "Mereka sangat dihormati"),
        ],
    ),
    # Edge returns "Jl." without its dot and "Rp. 10.000" as one word.
    (
        "Harganya Rp. 10.000 per porsi. Toko Ny. Siti ada di Jl. Sudirman. Ayo mampir!",
        [
            ("Harganya", 0.1, 0.8625),
            ("Rp. 10.000", 0.8625, 2.2625),
            ("per", 2.2625, 2.4625),
            ("porsi", 2.4625, 3.1625),
            ("Toko", 4.0, 4.425),
            ("Ny.", 4.425, 4.7875),
            ("Siti", 4.7875, 5.25),
            ("ada", 5.25, 5.7375),
            ("di", 5.7375, 5.925),
            ("Jl", 5.925, 6.6),
            ("Sudirman", 7.4375, 8.4875),
            ("Ayo", 9.325, 9.725),
            ("mampir", 9.725, 10.4375),
        ],
        [
            ("00:00:00,100 --> 00:00:03,162", "Harganya Rp. 10.000 per porsi"),
            ("00:00:04,000 --> 00:00:08,488", "Toko Ny. Siti ada di Jl. Sudirman"),
            ("00:00:09,325 --> 00:00:10,438", "Ayo mampir"),
        ],
    ),
]


@pytest.mark.parametrize("script,words,captions", CASES)
def test_edge_words_give_an_indonesian_abbreviation_and_its_name_one_subtitle(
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
