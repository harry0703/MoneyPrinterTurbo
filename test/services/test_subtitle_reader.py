"""SRT cue boundaries shared by correction and rendering."""
import tempfile
import unittest
from pathlib import Path

from app.utils.subtitle_reader import file_to_subtitles, moviepy_subtitles


class SubtitleReaderTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "captions.srt"

    def test_skip_incomplete_timing_before_a_valid_cue(self):
        timing = "00:00:03,000 --> 00:00:05,500"
        for invalid in (
            "Recorded at 00:00:01,000",
            "00:00:01,000 -->",
            "00:00:01,000 00:00:02,000",
            "00:00:01,000 --> 00:00:02,",
        ):
            with self.subTest(invalid=invalid):
                self.path.write_text(
                    f"1\n{invalid}\nSkip me\n\n2\n{timing}\nKeep me", encoding="utf-8"
                )
                self.assertEqual(file_to_subtitles(self.path), [(1, timing, "Keep me")])
                self.assertEqual(moviepy_subtitles(self.path), [((3.0, 5.5), "Keep me")])

    def test_preserve_timecodes_in_text_and_read_only_header_boundaries(self):
        timing = "00:00:01,500\t-->\t00:00:02,000"
        caption = "Rewind to\n00:00:03,000 --> 00:00:04,000"
        self.path.write_text(
            f"{timing}\n{caption}\n\n2\n00:00:06,000 --> 00:00:08,000\nNext",
            encoding="utf-8-sig",
        )
        self.assertEqual(file_to_subtitles(self.path)[0], (1, timing, caption))
        self.assertEqual(
            moviepy_subtitles(self.path),
            [((1.5, 2.0), caption), ((6.0, 8.0), "Next")],
        )

    def test_no_valid_headers(self):
        self.path.write_text("1\n00:00:01,000\nCaption\n", encoding="utf-8")
        self.assertEqual(moviepy_subtitles(self.path), [])

    def test_skip_empty_cues_between_captions_and_at_eof(self):
        timing = "00:00:01,000 --> 00:00:02,000"
        self.path.write_text(
            "1\n00:00:00,000 --> 00:00:01,000\n \t\n"
            f"2\n{timing}\nKeep me\n\n3\n00:00:02,000 --> 00:00:03,000",
            encoding="utf-8",
        )
        self.assertEqual(file_to_subtitles(self.path), [(1, timing, "Keep me")])
        self.assertEqual(moviepy_subtitles(self.path), [((1.0, 2.0), "Keep me")])

    def test_timing_alone_is_not_a_caption(self):
        self.path.write_text("1\n00:00:00,000 --> 00:00:01,000\n\n", encoding="utf-8")
        self.assertEqual(file_to_subtitles(self.path), [])
        self.assertEqual(moviepy_subtitles(self.path), [])
