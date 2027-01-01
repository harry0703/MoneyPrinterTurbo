import pytest

from app.utils.subtitle_reader import file_to_subtitles
from app.utils.subtitle_writer import write_subtitle_file


@pytest.mark.parametrize("content", ["Transcription failed --> retry later", "1\nstart --> end\nA caption\n"])
def test_arrow_prose_cannot_replace_existing_captions(tmp_path, content):
    destination = tmp_path / "captions.srt"
    original = "1\n00:00:00,000 --> 00:00:01,000\nExisting caption\n"
    destination.write_text(original, encoding="utf-8")
    assert write_subtitle_file(str(destination), content) is False
    assert destination.read_text(encoding="utf-8") == original
    assert list(tmp_path.iterdir()) == [destination]


def test_real_timing_header_can_publish_caption_text_containing_arrows(tmp_path):
    destination = tmp_path / "captions.srt"
    content = "1\n00:00:00,000 --> 00:00:01,000\nleft --> right\n"
    assert write_subtitle_file(str(destination), content) is True
    assert destination.read_text(encoding="utf-8") == content


@pytest.mark.parametrize("ending", ["", "\n", "\r\n \t\r\n", "\n\n2\n00:00:01,000 --> 00:00:02,000\n"])
def test_timing_without_caption_preserves_existing_subtitles(tmp_path, ending):
    destination = tmp_path / "captions.srt"
    original = "1\n00:00:00,000 --> 00:00:01,000\nExisting caption\n"
    destination.write_text(original, encoding="utf-8")
    content = "1\n00:00:00,000 --> 00:00:01,000" + ending
    assert write_subtitle_file(str(destination), content) is False
    assert destination.read_text(encoding="utf-8") == original


@pytest.mark.parametrize("timing", [
    "00:00:01,000 --> 00:00:01,000",
    "00:00:01,001 --> 00:00:01,000",
    "100:00:00,000 --> 99:59:59,999",
    "01:00:00,000 --> 001:00:00,000",
])
def test_nonpositive_duration_preserves_existing_subtitles(tmp_path, timing):
    destination = tmp_path / "captions.srt"
    original = "1\n00:00:00,000 --> 00:00:01,000\nExisting caption\n"
    destination.write_text(original, encoding="utf-8")
    assert write_subtitle_file(str(destination), f"1\n{timing}\nReplacement\n") is False
    assert destination.read_text(encoding="utf-8") == original
    assert list(tmp_path.iterdir()) == [destination]


@pytest.mark.parametrize("end", ["00:00:01,000", "00:00:00,999"])
def test_timing_example_in_caption_cannot_replace_existing_subtitles(tmp_path, end):
    destination = tmp_path / "captions.srt"
    original = b"1\r\n00:00:00,000 --> 00:00:02,000\r\nExisting caption\r\n"
    destination.write_bytes(original)
    content = (
        f"1\n00:00:01,000 --> {end}\nRewind to\n"
        "00:00:03,000 --> 00:00:04,000\nand play again"
    )
    assert write_subtitle_file(destination, content) is False
    assert destination.read_bytes() == original
    assert list(tmp_path.iterdir()) == [destination]


@pytest.mark.parametrize("newline", ["\n", "\r\n"])
def test_timing_after_blank_line_is_a_new_cue(tmp_path, newline):
    destination = tmp_path / "captions.srt"
    timing = "00:00:03,000 --> 00:00:04,000"
    content = (
        "1\n00:00:01,000 --> 00:00:01,000\nRewind to\n \t\n"
        f"{timing}\nand play again"
    ).replace("\n", newline)
    assert write_subtitle_file(destination, content) is True
    assert file_to_subtitles(destination) == [
        (1, "00:00:01,000 --> 00:00:01,000", "Rewind to"),
        (2, timing, "and play again"),
    ]


def test_later_positive_duration_can_cross_the_hundred_hour_mark(tmp_path):
    destination = tmp_path / "captions.srt"
    content = (
        "1\n00:00:00,000 --> 00:00:00,000\nEmpty interval\n\n"
        "2\n99:59:59,999\t-->\t100:00:00,000 X1:10 X2:20 Y1:30 Y2:40\nHello"
    )
    assert write_subtitle_file(str(destination), content) is True
    assert destination.read_text(encoding="utf-8") == content


def test_later_caption_can_publish_without_final_newline(tmp_path):
    destination = tmp_path / "captions.srt"
    content = "1\n00:00:00,000 --> 00:00:01,000\n\n2\n00:00:01,000 --> 00:00:02,000\nHello"
    assert write_subtitle_file(str(destination), content) is True
    assert destination.read_text(encoding="utf-8") == content
