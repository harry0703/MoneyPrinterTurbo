from datetime import timedelta

import pytest
from edge_tts import SubMaker
from edge_tts.srt_composer import Subtitle

from app.services import subtitle, voice
from app.utils import utils


@pytest.mark.parametrize(
    "script,lines",
    [
        ("Пейте жидкость, т. е. воду.", ["Пейте жидкость", "т. е. воду"]),
        ("Пейте жидкость, т.\tе.\tводу.", ["Пейте жидкость", "т.\tе.\tводу"]),
        ("Это важно, т.  к.  вода полезна.", ["Это важно", "т.  к.  вода полезна"]),
        ("Это важно, т.\u00a0к. вода полезна.", ["Это важно", "т.\u00a0к. вода полезна"]),
        # "и т. д." can end a sentence, so only the dot inside it stays.
        ("Чай, кофе и т. д. Пейте воду.", ["Чай", "кофе и т. д", "Пейте воду"]),
        ("Чай, кофе и т. п.", ["Чай", "кофе и т. п"]),
        ("Это буква т. Дальше буква у.", ["Это буква т", "Дальше буква у"]),
    ],
)
def test_script_split_keeps_russian_abbreviations_together(script, lines):
    assert utils.split_string_by_punctuations(script) == lines


@pytest.mark.parametrize(
    "script,lines",
    [
        ("В 2025 г. в Москве открыли музей.", ["В 2025 г. в Москве открыли музей"]),
        ("В 2025г.\u00a0открыли музей.", ["В 2025г.\u00a0открыли музей"]),
        ("В XIX в. люди жили иначе.", ["В XIX в. люди жили иначе"]),
        ("Рим рос до 300 г. до н. э. и позже.", ["Рим рос до 300 г. до н. э. и позже"]),
        ("Он заработал 10 тыс. рублей.", ["Он заработал 10 тыс. рублей"]),
        ("Бюджет 5 млн. долларов.", ["Бюджет 5 млн. долларов"]),
        ("Гуляйте 5 мин. в день.", ["Гуляйте 5 мин. в день"]),
        ("Чай и др. напитки.", ["Чай и др. напитки"]),
        ("Он вырос в г. Казань.", ["Он вырос в г. Казань"]),
        ("На ул. Ленина открыт музей.", ["На ул. Ленина открыт музей"]),
        ("Об этом рассказал проф. Иванов.", ["Об этом рассказал проф. Иванов"]),
        # Before a new sentence the same abbreviations still end the line.
        ("Это было в 2025 г. Потом всё изменилось.", ["Это было в 2025 г", "Потом всё изменилось"]),
        ("Это было в 1930-е г. Страна росла.", ["Это было в 1930-е г", "Страна росла"]),
        ("Мы на 3-й ул. Приходите.", ["Мы на 3-й ул", "Приходите"]),
        ("Мы на той же ул. Приходите.", ["Мы на той же ул", "Приходите"]),
        ("Рим основан до н. э. Он вырос.", ["Рим основан до н. э", "Он вырос"]),
        ("Цена 500 руб. Берите.", ["Цена 500 руб", "Берите"]),
        ("Мы на Тверской ул. Приходите.", ["Мы на Тверской ул", "Приходите"]),
        ("Это буква в. Дальше буква у.", ["Это буква в", "Дальше буква у"]),
        ("В 2025 г.\nв Москве", ["В 2025 г", "в Москве"]),
        # "им" is also the word "them", so "им." is left as it was.
        ("Я помог им. Потом ушёл.", ["Я помог им", "Потом ушёл"]),
    ],
)
def test_script_split_keeps_russian_years_numbers_and_places_together(script, lines):
    assert utils.split_string_by_punctuations(script) == lines


def test_edge_captions_keep_a_russian_year_in_one_cue(tmp_path):
    sub_maker = SubMaker()
    words = ["В", "2025", "г", "в", "Москве", "продали", "10", "тыс", "билетов"]
    sub_maker.cues = [
        Subtitle(i + 1, timedelta(seconds=i), timedelta(seconds=i + 1), word)
        for i, word in enumerate(words)
    ]
    path = tmp_path / "russian.srt"

    voice.create_subtitle(sub_maker, "В 2025 г. в Москве продали 10 тыс. билетов.", str(path))

    assert subtitle.file_to_subtitles(str(path)) == [
        (1, "00:00:00,000 --> 00:00:09,000", "В 2025 г. в Москве продали 10 тыс. билетов")
    ]
