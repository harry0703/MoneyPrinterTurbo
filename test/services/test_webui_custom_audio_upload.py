import io
import tempfile
import wave
from pathlib import Path
from unittest.mock import patch


from app.models.schema import VideoParams
from app.services import bgm as bgm_service
from app.utils import utils
from webui.features.generation import submission




class _StoppedUpload(Exception):
    pass


class _FakeStreamlit:
    def __init__(self):
        self.errors = []

    def error(self, message):
        self.errors.append(message)

    def stop(self):
        raise _StoppedUpload()


def _upload(name: str, content: bytes) -> io.BytesIO:
    uploaded = io.BytesIO(content)
    uploaded.name = name
    return uploaded


def _wav_bytes() -> bytes:
    output = io.BytesIO()
    with wave.open(output, "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(16000)
        wav.writeframes(b"\x00\x00" * 1600)
    return output.getvalue()


def _run_webui_audio_block(uploaded_audio_file, task_dir, stage_dir):
    """Call the real upload staging path without starting a worker."""
    st = _FakeStreamlit()
    params = VideoParams(video_subject="Custom audio test")
    with (
        patch.object(utils, "task_dir", return_value=str(Path(task_dir).parent)),
        patch.object(bgm_service, "uploaded_bgm_dir", return_value=stage_dir),
        patch.object(submission, "st", st),
        patch.object(submission, "_remove_active_generation_task"),
        patch.object(submission, "get_reusable_full_voice_preview", return_value=None),
    ):
        try:
            submission.stage_generation_uploads("task-1", params, [], uploaded_audio_file, None, "upload", tr=lambda value: value)
        except _StoppedUpload:
            pass
    return params, st


def test_webui_rejects_corrupt_custom_audio_before_task_start():
    with tempfile.TemporaryDirectory() as temp_dir:
        task_dir = Path(temp_dir, "task-1")
        stage_dir = Path(temp_dir, "bgm")
        task_dir.mkdir()
        stage_dir.mkdir()
        params, st = _run_webui_audio_block(
            _upload("voice.wav", b"not a WAV file"), str(task_dir), str(stage_dir)
        )

        assert st.errors
        assert not params.custom_audio_file
        assert list(task_dir.iterdir()) == []
        assert list(stage_dir.iterdir()) == []


def test_webui_enforces_custom_audio_size_limit():
    with tempfile.TemporaryDirectory() as temp_dir:
        task_dir = Path(temp_dir, "task-1")
        stage_dir = Path(temp_dir, "bgm")
        task_dir.mkdir()
        stage_dir.mkdir()
        with patch.object(bgm_service, "MAX_BGM_UPLOAD_BYTES", 4):
            params, st = _run_webui_audio_block(
                _upload("voice.wav", _wav_bytes()), str(task_dir), str(stage_dir)
            )

        assert st.errors
        assert not params.custom_audio_file
        assert list(task_dir.iterdir()) == []
        assert list(stage_dir.iterdir()) == []


def test_webui_keeps_valid_voiceover_in_the_current_task_directory():
    audio_data = _wav_bytes()
    with tempfile.TemporaryDirectory() as temp_dir:
        task_dir = Path(temp_dir, "task-1")
        stage_dir = Path(temp_dir, "bgm")
        task_dir.mkdir()
        stage_dir.mkdir()
        params, st = _run_webui_audio_block(
            _upload("voice.wav", audio_data), str(task_dir), str(stage_dir)
        )

        assert st.errors == []
        saved_path = Path(params.custom_audio_file)
        assert saved_path.parent == task_dir.resolve()
        assert saved_path.read_bytes() == audio_data
        assert list(stage_dir.iterdir()) == []
