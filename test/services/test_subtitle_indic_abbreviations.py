from datetime import timedelta

import pytest
from edge_tts import SubMaker
from edge_tts.srt_composer import Subtitle

from app.services import subtitle, voice
from app.utils import utils


@pytest.mark.parametrize(
    "script,lines",
    [
        # Spelled letters. The vowel signs in "बी" and "जे" are not letters for str.isalpha().
        ("बी.जे.पी. ने चुनाव जीता।", ["बी.जे.पी. ने चुनाव जीता"]),
        ("डब्ल्यू.एच.ओ. की रिपोर्ट आई।", ["डब्ल्यू.एच.ओ. की रिपोर्ट आई"]),
        ("उसने एम.ए. पास किया।", ["उसने एम.ए. पास किया"]),
        ("यह ई.पू. 500 की बात है।", ["यह ई.पू. 500 की बात है"]),
        ("এইচ.এস.সি. পরীক্ষা শুরু।", ["এইচ.এস.সি. পরীক্ষা শুরু"]),
        ("எம்.ஜி.ஆர். நடித்தார்.", ["எம்.ஜி.ஆர். நடித்தார்"]),
        ("డబ్ల్యూ.హెచ్.ఓ. నివేదిక.", ["డబ్ల్యూ.హెచ్.ఓ. నివేదిక"]),
        # Units, with and without the last dot.
        ("गाँव 5 कि.मी. दूर है।", ["गाँव 5 कि.मी. दूर है"]),
        ("गाँव 5 कि.मी दूर है।", ["गाँव 5 कि.मी दूर है"]),
        ("ঢাকা ৫ কি.মি. দূরে।", ["ঢাকা ৫ কি.মি. দূরে"]),
        # Titles before a name.
        ("डॉ. शर्मा और प्रो. वर्मा मिले।", ["डॉ. शर्मा और प्रो. वर्मा मिले"]),
        ("डॉ.शर्मा आए।", ["डॉ.शर्मा आए"]),
        ("श्री. पाटील आले.", ["श्री. पाटील आले"]),
        ("ডা. রহমান এলেন। মো. করিম গেলেন।", ["ডা. রহমান এলেন", "মো. করিম গেলেন"]),
        ("स्व. लता मंगेशकर गायिका थीं।", ["स्व. लता मंगेशकर गायिका थीं"]),
        # Units, rupees and years with one dot, after a number.
        (
            "इसकी लंबाई 72.7 मी. है और चौड़ाई ६४ मी. है।",
            ["इसकी लंबाई 72.7 मी. है और चौड़ाई ६४ मी. है"],
        ),
        ("चादर 5सेमी. मोटी है।", ["चादर 5सेमी. मोटी है"]),
        ("टिकट 1,500 रु. का है।", ["टिकट 1,500 रु. का है"]),
        ("सन् 1903 ई. में विमान उड़ा।", ["सन् 1903 ई. में विमान उड़ा"]),
        ("326 ई.पू. में सिकंदर आया।", ["326 ई.पू. में सिकंदर आया"]),
        ("छेद 1.5 मि.मी. का है।", ["छेद 1.5 मि.मी. का है"]),
        # Abbreviations before a number.
        ("यह नं. 1 टीम है।", ["यह नं. 1 टीम है"]),
        ("क्र. ५ और पृ. 12 देखें।", ["क्र. ५ और पृ. 12 देखें"]),
    ],
)
def test_script_split_keeps_indic_abbreviations_together(script, lines):
    assert utils.split_string_by_punctuations(script) == lines


@pytest.mark.parametrize(
    "script,lines",
    [
        # A full stop after a whole word still ends the line, with or without a space.
        ("अच्छा है. अब चलो.", ["अच्छा है", "अब चलो"]),
        ("अच्छा है.अब चलो.", ["अच्छा है", "अब चलो"]),
        ("राम आया.श्याम गया.", ["राम आया", "श्याम गया"]),
        # So does the last dot of an abbreviation when nothing follows in the sentence.
        ("वह बी.जे.पी. में है। यह बी.जे.पी.", ["वह बी.जे.पी. में है", "यह बी.जे.पी"]),
        ("बी.जे.पी., कांग्रेस और सपा", ["बी.जे.पी", "कांग्रेस और सपा"]),
        ("उसने एम.ए. किया। फिर गया।", ["उसने एम.ए. किया", "फिर गया"]),
        ("लंबाई 64 मी.", ["लंबाई 64 मी"]),
        ("लंबाई 64 मी., चौड़ाई 20 मी.", ["लंबाई 64 मी", "चौड़ाई 20 मी"]),
        # The same letters end a sentence when they are a word or the end of one.
        ("यह उसी से. अब चलो.", ["यह उसी से", "अब चलो"]),
        ("यहाँ 5 आदमी. वे चले गए.", ["यहाँ 5 आदमी", "वे चले गए"]),
        ("वह 2 भाई. वे मिले.", ["वह 2 भाई", "वे मिले"]),
    ],
)
def test_script_split_still_ends_indic_sentences(script, lines):
    assert utils.split_string_by_punctuations(script) == lines


# Made-up word timings: a voice service can return an abbreviation as one word or as several.
@pytest.mark.parametrize(
    "words",
    [
        ["डॉ.", "शर्मा", "बी.जे.पी.", "में", "हैं", "वे", "मिले"],
        ["डॉ", "शर्मा", "बी", "जे", "पी", "में", "हैं", "वे", "मिले"],
    ],
    ids=["one-word", "separate-words"],
)
def test_indic_abbreviation_stays_in_one_subtitle(tmp_path, words):
    sub_maker = SubMaker()
    for index, word in enumerate(words):
        sub_maker.cues.append(
            Subtitle(
                index=index + 1,
                start=timedelta(seconds=index),
                end=timedelta(seconds=index + 0.9),
                content=word,
            )
        )
    subtitle_file = tmp_path / "subtitle.srt"

    voice.create_subtitle(
        sub_maker, "डॉ. शर्मा बी.जे.पी. में हैं। वे मिले।", str(subtitle_file)
    )

    items = subtitle.file_to_subtitles(str(subtitle_file))
    assert [text for _, _, text in items] == ["डॉ. शर्मा बी.जे.पी. में हैं", "वे मिले"]
