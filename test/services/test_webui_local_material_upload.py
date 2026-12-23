import io
import tempfile
from pathlib import Path
from unittest.mock import patch

from PIL import Image

from app.models.schema import VideoParams
from app.services import material_upload as material_upload_service
from app.utils import utils
from webui.features.generation import submission




class _StoppedUpload(Exception):
    pass


class _FakeStreamlit:
    def __init__(self):
        self.session_state = {}
        self.errors = []

    def error(self, message):
        self.errors.append(message)

    def stop(self):
        raise _StoppedUpload()


def _upload(name: str, content: bytes) -> io.BytesIO:
    uploaded = io.BytesIO(content)
    uploaded.name = name
    return uploaded


def _image_bytes() -> bytes:
    output = io.BytesIO()
    Image.new("RGB", (2, 2), "red").save(output, format="PNG")
    return output.getvalue()


def _run_webui_upload_block(files, temp_dir):
    """Call the real upload staging path without starting a worker."""
    st = _FakeStreamlit()
    params = VideoParams(video_subject="Local material test", video_source="local")
    with (
        patch.object(utils, "storage_dir", return_value=temp_dir),
        patch.object(submission, "st", st),
        patch.object(submission, "_remove_active_generation_task"),
        patch.object(submission, "get_reusable_full_voice_preview", return_value=None),
    ):
        try:
            submission.stage_generation_uploads("task-1", params, files, None, None, "none", tr=lambda value: value)
        except _StoppedUpload:
            pass
    return params, st


def test_webui_rejects_invalid_image_before_starting_task():
    with tempfile.TemporaryDirectory() as temp_dir:
        params, st = _run_webui_upload_block(
            [_upload("fake.png", b"not an image")], temp_dir
        )

        assert st.errors
        assert not params.video_materials
        assert list(Path(temp_dir).iterdir()) == []


def test_webui_rolls_back_earlier_files_when_later_upload_is_invalid():
    with tempfile.TemporaryDirectory() as temp_dir:
        params, st = _run_webui_upload_block(
            [_upload("valid.png", _image_bytes()), _upload("invalid.png", b"bad")],
            temp_dir,
        )

        assert st.errors
        assert not params.video_materials
        assert list(Path(temp_dir).iterdir()) == []


def test_webui_enforces_image_size_limit():
    with tempfile.TemporaryDirectory() as temp_dir:
        with patch.object(
            material_upload_service, "MAX_IMAGE_MATERIAL_UPLOAD_BYTES", 4
        ):
            params, st = _run_webui_upload_block(
                [_upload("too-large.png", _image_bytes())], temp_dir
            )

        assert st.errors
        assert not params.video_materials
        assert list(Path(temp_dir).iterdir()) == []


def test_webui_persists_valid_image_and_session_materials():
    image_data = _image_bytes()
    with tempfile.TemporaryDirectory() as temp_dir:
        params, st = _run_webui_upload_block(
            [_upload("valid.png", image_data)], temp_dir
        )

        assert st.errors == []
        assert len(params.video_materials) == 1
        saved_path = Path(params.video_materials[0].url)
        assert saved_path.parent == Path(temp_dir)
        assert saved_path.read_bytes() == image_data
        assert st.session_state["local_video_materials"][0]["url"] == str(saved_path)
