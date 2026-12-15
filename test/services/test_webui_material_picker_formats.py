"""Check the material panel's actual uploader contract without starting Streamlit."""

from unittest.mock import Mock

import pytest

from app.services import material_upload
from webui.features.material import panel


def _picker_types(monkeypatch):
    st = Mock()
    monkeypatch.setattr(panel, "st", st)
    assert panel.render_local_material_upload(tr=lambda text: text) is st.file_uploader.return_value
    st.file_uploader.assert_called_once()
    assert st.file_uploader.call_args.kwargs["key"] == "local_video_materials_uploader"
    assert st.file_uploader.call_args.kwargs["accept_multiple_files"] is True
    return st.file_uploader.call_args.kwargs["type"]


@pytest.mark.parametrize("extension", [".bmp", ".webm"])
def test_local_picker_accepts_formats_supported_by_upload_service(extension, monkeypatch):
    assert material_upload.sanitize_material_filename("local" + extension)
    picker = _picker_types(monkeypatch)
    assert extension[1:] in picker
    assert extension[1:].upper() in picker


def test_picker_tracks_service_formats_without_duplicates(monkeypatch):
    picker = _picker_types(monkeypatch)
    expected = {
        value.removeprefix(".")
        for value in material_upload.SUPPORTED_MATERIAL_EXTENSIONS
    }
    assert set(picker) == expected | {value.upper() for value in expected}
    assert len(picker) == len(set(picker))
