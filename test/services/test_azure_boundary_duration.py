from datetime import timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch
import azure.cognitiveservices.speech as sdk
from app.providers.tts import azure
from app.services import subtitle, voice


class TestAzureBoundaryDuration(unittest.TestCase):
    def test_sdk_timedeltas_preserve_exact_seconds_and_submillisecond_ticks(self):
        for duration, ticks in [(timedelta(0), 0), (timedelta(seconds=1), 10000000), (timedelta(microseconds=123456), 1234560)]:
            with self.subTest(duration=duration):
                captured = {}
                synthesizer = Mock()
                synthesizer.synthesis_word_boundary.connect.side_effect = lambda callback: captured.update(callback=callback)
                def configure_output(*, filename):
                    captured["filename"] = filename
                    return Mock()

                def speak(ssml):
                    # This duration-only SDK fixture must also fulfill the
                    # completed file-output contract before publication.
                    Path(captured["filename"]).write_bytes(b"fixture-audio")
                    captured["callback"](SimpleNamespace(duration=duration, audio_offset=123, text="word", boundary_type=sdk.SpeechSynthesisBoundaryType.Word))
                    return SimpleNamespace(get=lambda: SimpleNamespace(reason=sdk.ResultReason.SynthesizingAudioCompleted))
                synthesizer.speak_ssml_async.side_effect = speak
                with TemporaryDirectory() as directory, patch.dict(voice.config.azure, {"speech_key": "test-key", "speech_region": "test-region"}), patch.object(sdk.audio, "AudioOutputConfig", side_effect=configure_output), patch.object(sdk, "SpeechConfig"), patch.object(sdk, "SpeechSynthesizer", return_value=synthesizer):
                    output = Path(directory) / "narration.mp3"
                    result = azure.azure_tts_v2("Word.", "en-US-AriaNeural-V2-Female", str(output))
                    self.assertEqual(output.read_bytes(), b"fixture-audio")
                self.assertIsNotNone(result)
                self.assertEqual(result.offset, [(123, 123 + ticks)])

    def test_punctuation_events_stay_out_of_the_captions(self):
        captured = {}
        synthesizer = Mock()
        synthesizer.synthesis_word_boundary.connect.side_effect = lambda callback: captured.update(callback=callback)

        def configure_output(*, filename):
            captured["filename"] = filename
            return Mock()

        def speak(ssml):
            Path(captured["filename"]).write_bytes(b"fixture-audio")
            word, mark = sdk.SpeechSynthesisBoundaryType.Word, sdk.SpeechSynthesisBoundaryType.Punctuation
            events = [("Tom", word), ("&", word), ("Jerry", word), (".", mark), ("你好", word), ("。", mark)]
            for second, (text, boundary_type) in enumerate(events):
                captured["callback"](SimpleNamespace(duration=timedelta(seconds=1), audio_offset=second * 10000000, text=text, boundary_type=boundary_type))
            return SimpleNamespace(get=lambda: SimpleNamespace(reason=sdk.ResultReason.SynthesizingAudioCompleted))

        synthesizer.speak_ssml_async.side_effect = speak
        script = "Tom & Jerry. 你好。"
        with TemporaryDirectory() as directory, patch.dict(voice.config.azure, {"speech_key": "test-key", "speech_region": "test-region"}), patch.object(sdk.audio, "AudioOutputConfig", side_effect=configure_output), patch.object(sdk, "SpeechConfig"), patch.object(sdk, "SpeechSynthesizer", return_value=synthesizer):
            sub_maker = azure.azure_tts_v2(script, "en-US-AriaNeural-V2-Female", str(Path(directory) / "narration.mp3"))
            captions = str(Path(directory) / "captions.srt")
            voice.create_subtitle(sub_maker, script, captions, word_level=True)
            self.assertEqual([cue[2] for cue in subtitle.file_to_subtitles(captions)], ["Tom", "&", "Jerry", "你好"])
            voice.create_subtitle(sub_maker, script, captions)
            # The second sentence starts with its first word, not with the full stop before it.
            self.assertEqual(
                [cue[1:] for cue in subtitle.file_to_subtitles(captions)],
                [("00:00:00,000 --> 00:00:03,000", "Tom & Jerry"), ("00:00:04,000 --> 00:00:05,000", "你好")],
            )
