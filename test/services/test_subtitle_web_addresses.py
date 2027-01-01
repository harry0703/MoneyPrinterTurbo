import pytest
from edge_tts import SubMaker

from app.providers.tts.audio import populate_legacy_submaker_with_full_text
from app.services import subtitle, voice
from app.utils import utils


@pytest.mark.parametrize(
    "script,lines",
    [
        ("Visit https://example.com. Then sign in.", ["Visit https://example.com", "Then sign in"]),
        ("打开https://example.com/search?q=1。继续。", ["打开https://example.com/search?q=1", "继续"]),
        ("See HTTP://localhost:8000/docs, then retry.", ["See HTTP://localhost:8000/docs", "then retry"]),
        ("See https://example.com/a;b; then retry.", ["See https://example.com/a;b", "then retry"]),
        ("See https://example.com/?q=a,b, then retry.", ["See https://example.com/?q=a,b", "then retry"]),
        ("Note: ready? Go!", ["Note", "ready", "Go"]),
    ],
)
def test_script_split_keeps_web_addresses_but_still_splits_prose(script, lines):
    assert utils.split_string_by_punctuations(script) == lines


@pytest.mark.parametrize(
    "address",
    [
        "https://example.com/search?q=vue",
        "https://example.com/search?q=a,b",
        "https://example.com/a;b",
    ],
)
def test_web_address_survives_subtitle_generation(tmp_path, address):
    script = f"Visit {address}. Try it."
    subtitle_file = tmp_path / "subtitle.srt"
    sub_maker = populate_legacy_submaker_with_full_text(SubMaker(), script, 4.0)

    voice.create_subtitle(sub_maker, script, str(subtitle_file))

    cues = subtitle.file_to_subtitles(str(subtitle_file))
    assert [text for _, _, text in cues] == [f"Visit {address}", "Try it"]
