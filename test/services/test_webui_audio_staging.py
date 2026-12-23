import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from webui.features.generation import submission
from webui.features.generation.staging import stage_task_audio


class _StopGeneration(Exception):
    pass


class _PartialWrite:
    def __init__(self, file):
        self.file = file

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        self.file.close()

    def write(self, data):
        self.file.write(data[:4])
        raise OSError("no space left on device")


class TestWebuiAudioStaging(unittest.TestCase):
    def execute_audio_branch(self, kind, directory):
        target = Path(directory) / "test-task" / "audio.mp3"
        target.parent.mkdir()
        removed = Mock()
        preview = {"audio_bytes": b"complete narration", "duration": 1.0}
        st = SimpleNamespace(stop=Mock(side_effect=_StopGeneration), error=Mock())
        upload = SimpleNamespace(name="voice.mp3", getbuffer=lambda: b"complete narration")
        uploaded = upload if kind == "uploaded_audio_file" else None
        cached = preview if kind == "reusable_voice_preview" else None
        original_fdopen = os.fdopen
        with (
            patch.object(submission, "st", st),
            patch.object(submission, "_remove_active_generation_task", removed),
            patch.object(submission, "get_reusable_full_voice_preview", return_value=cached),
            patch.object(submission.utils, "task_dir", return_value=directory),
            patch.object(submission, "build_uploaded_file_path", return_value=str(target)),
            patch.object(submission.bgm_service, "validate_bgm_upload"),
            patch.object(os, "fdopen", side_effect=lambda *args, **kwargs: _PartialWrite(original_fdopen(*args, **kwargs))),
        ):
            with self.assertRaises(_StopGeneration):
                submission.stage_generation_uploads(
                    "test-task", SimpleNamespace(video_source="pexels"),
                    [], uploaded, None, "tts", tr=lambda value: value,
                )
        removed.assert_called_once_with("test-task")
        st.error.assert_called_once()
        self.assertEqual(list(target.parent.iterdir()), [])
        if kind == "reusable_voice_preview":
            self.assertEqual(preview["audio_bytes"], b"complete narration")

    def test_uploaded_narration_disk_failure_cleans_file_and_active_task(self):
        with tempfile.TemporaryDirectory() as directory:
            self.execute_audio_branch("uploaded_audio_file", directory)

    def test_reusable_preview_disk_failure_retains_cache_and_clears_active_task(self):
        with tempfile.TemporaryDirectory() as directory:
            self.execute_audio_branch("reusable_voice_preview", directory)

    def test_success_publishes_complete_audio_and_no_staging_files(self):
        with tempfile.TemporaryDirectory() as directory:
            target = Path(directory) / "audio.mp3"
            stage_task_audio(str(target), b"complete narration")
            self.assertEqual(target.read_bytes(), b"complete narration")
            self.assertEqual(list(Path(directory).iterdir()), [target])

    def test_publish_failure_preserves_existing_audio_and_cleans_staging(self):
        with tempfile.TemporaryDirectory() as directory:
            target = Path(directory) / "audio.mp3"
            target.write_bytes(b"existing narration")
            with patch.object(os, "replace", side_effect=OSError("destination locked")):
                with self.assertRaisesRegex(OSError, "destination locked"):
                    stage_task_audio(str(target), b"complete narration")
            self.assertEqual(target.read_bytes(), b"existing narration")
            self.assertEqual(list(Path(directory).iterdir()), [target])
