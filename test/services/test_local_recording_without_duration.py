import subprocess
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from moviepy import VideoFileClip

from app import asgi
from app.config import config
from app.models.schema import MaterialInfo, VideoAspect, VideoConcatMode
from app.services import video
from app.utils import utils


def _ffmpeg(*args, **kwargs):
    command = [utils.get_ffmpeg_binary(), "-nostdin", "-v", "error", "-y", *args]
    return subprocess.run([str(arg) for arg in command], check=True, **kwargs).stdout


def _recording(audio_seconds):
    # Red, then blue after 1 s. Writing to a pipe leaves the duration out, like a
    # browser recording that is saved in parts or a recorder that was interrupted.
    return _ffmpeg(
        "-f", "lavfi", "-i", "color=red:s=480x480:r=10:d=1",
        "-f", "lavfi", "-i", "color=blue:s=480x480:r=10:d=1",
        "-f", "lavfi", "-i", f"anullsrc=r=48000:cl=mono:d={audio_seconds}",
        "-filter_complex", "[0][1]concat=n=2[v]", "-map", "[v]", "-map", "2:a",
        "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac",
        "-f", "matroska", "pipe:1", capture_output=True,
    )  # fmt: skip


def _color(clip, seconds):
    red, _, blue = (int(value) for value in clip.get_frame(seconds)[32, 32])
    return "red" if red > blue else "blue"


@pytest.fixture
def materials_dir(tmp_path, monkeypatch):
    directory = tmp_path / "local videos"
    directory.mkdir()
    monkeypatch.setattr(utils, "storage_dir", lambda *args, **kwargs: str(directory))
    monkeypatch.setitem(config.app, "api_key", "")
    monkeypatch.setitem(config.app, "video_codec", "libx264")
    return directory


@pytest.mark.parametrize("audio_seconds", [1, 4])
def test_uploaded_recording_without_a_duration_is_rendered(
    materials_dir, tmp_path, monkeypatch, audio_seconds
):
    client = TestClient(asgi.app)
    endpoint = "/api/v1/video_materials"
    recording = _recording(audio_seconds)
    upload = client.post(endpoint, files={"file": ("recording.mkv", recording)})
    assert upload.status_code == 200
    source = upload.json()["data"]["file"]

    for _ in range(2):  # A second task for the same recording uses the same copy.
        materials = video.preprocess_video([MaterialInfo(provider="local", url=source)])
        assert len(materials) == 1

    listed = client.get(endpoint).json()["data"]["files"]
    assert [item["file"] for item in listed] == [source]
    assert (materials_dir / source).read_bytes() == recording
    assert {path.name for path in materials_dir.iterdir()} == {
        source, Path(materials[0].url).name,
    }  # fmt: skip

    speech, output = tmp_path / "speech.wav", tmp_path / "combined.mp4"
    _ffmpeg("-f", "lavfi", "-i", "anullsrc=r=48000:cl=mono:d=3.5", speech)
    monkeypatch.setattr(VideoAspect, "to_resolution", lambda self: (64, 64))
    video.combine_videos(
        str(output), [material.url for material in materials], str(speech),
        video_aspect=VideoAspect.square, video_concat_mode=VideoConcatMode.sequential,
        max_clip_duration=5, threads=1,
    )  # fmt: skip
    # The two seconds of footage play completely, then start again.
    with VideoFileClip(str(output), audio=False) as rendered:
        assert [_color(rendered, t) for t in (0.5, 1.5, 2.5, 3.3)] == [
            "red", "blue", "red", "blue",
        ]  # fmt: skip


def test_file_that_cannot_be_copied_is_still_skipped(materials_dir):
    broken = materials_dir / "broken.mkv"
    broken.write_bytes(b"not a video")
    material = MaterialInfo(provider="local", url=broken.name)

    assert video.preprocess_video([material]) == []
    assert [path.name for path in materials_dir.iterdir()] == ["broken.mkv"]


def test_video_with_a_duration_is_used_without_a_copy(materials_dir):
    source = materials_dir / "clip.mkv"
    _ffmpeg("-f", "lavfi", "-i", "color=red:s=480x480:r=10:d=1", source)
    material = MaterialInfo(provider="local", url=source.name)

    (result,) = video.preprocess_video([material])
    assert result.url == str(source)
    assert [path.name for path in materials_dir.iterdir()] == ["clip.mkv"]
