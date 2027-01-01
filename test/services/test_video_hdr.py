import subprocess

import av
import numpy as np
import pytest
from moviepy import VideoFileClip
from moviepy.video.io.ffmpeg_reader import FFMPEG_VideoReader

from app.models.schema import VideoAspect, VideoConcatMode
from app.services import video
from app.utils import utils

# A saturated red that is darker than the highlights that are compressed.
SDR_RGB = (150, 30, 30)


def _ffmpeg(*args):
    command = [utils.get_ffmpeg_binary(), "-nostdin", "-v", "error", "-y", *args]
    subprocess.run([str(arg) for arg in command], check=True)


def _hdr_arguments(transfer, primaries="bt2020", tag=None):
    # The picture that a camera would record in HDR, with SDR white at 203 nits.
    matrix = {"bt2020": "bt2020nc", "bt709": "bt709"}[primaries]
    return [
        "-vf",
        f"{video._BT709_VIDEO_FILTER},format=yuv444p,"
        "zscale=t=linear:npl=203,format=gbrpf32le,"
        f"zscale=p={primaries}:t={transfer}:m={matrix}:r=tv:npl=203,format=yuv420p10le,"
        f"setparams=color_primaries={primaries}:color_trc={tag or transfer}"
        f":colorspace={matrix}:range=tv",
        "-c:v", "libx264", "-preset", "ultrafast", "-crf", "8",
    ]  # fmt: skip


def _hdr_footage(path, *colors):
    _ffmpeg(
        "-f", "lavfi", "-i", f"color=0x{bytes(SDR_RGB).hex()}:s=64x64:r=30:d=1",
        *_hdr_arguments(*colors), path,
    )  # fmt: skip


@pytest.mark.parametrize(
    "transfer, primaries",
    [("arib-std-b67", "bt2020"), ("smpte2084", "bt2020"), ("arib-std-b67", "bt709")],
)
def test_combined_video_keeps_the_colors_of_hdr_footage(
    tmp_path, monkeypatch, transfer, primaries
):
    source, speech, output = (
        tmp_path / name for name in ("iphone.mov", "speech.wav", "combined.mp4")
    )
    _hdr_footage(source, transfer, primaries)
    _ffmpeg("-f", "lavfi", "-i", "sine=frequency=220:duration=0.3", speech)
    monkeypatch.setitem(video.config.app, "video_codec", "libx264")
    video.combine_videos(
        str(output), [str(source)], str(speech), video_aspect=VideoAspect.square,
        video_concat_mode=VideoConcatMode.sequential, max_clip_duration=5, threads=1,
    )  # fmt: skip
    with VideoFileClip(str(output), audio=False) as rendered:
        pixel = rendered.get_frame(0.1)[32, 32].astype(int)
    # Without the conversion, BT.2020 red comes out as brown, more than 40 levels off.
    assert np.abs(pixel - SDR_RGB).max() <= 12


def test_hdr_reader_returns_the_same_frames_as_moviepy(tmp_path, monkeypatch):
    # With a filter that changes nothing, any difference is a wrong frame.
    source = tmp_path / "moving.mp4"
    _ffmpeg("-f", "lavfi", "-i", "testsrc=s=64x64:r=30000/1001:d=6", source)
    monkeypatch.setattr(video, "_HDR_TO_SDR_FILTER", "null")
    readers = [
        FFMPEG_VideoReader(str(source), decode_file=False),
        video._HdrVideoReader(str(source), "tin=arib-std-b67"),
    ]
    try:
        # The next frame, a skip, a seek forward and seeks back.
        for seconds in (0, 1 / 30, 0.5, 5, 0.7, 3.21, 0):
            expected, actual = (reader.get_frame(seconds) for reader in readers)
            assert np.array_equal(expected, actual), seconds
    finally:
        for reader in readers:
            reader.close()


def test_rotated_hdr_footage_stays_upright(tmp_path):
    upright, source = tmp_path / "upright.mov", tmp_path / "rotated.mov"
    _ffmpeg(
        "-f", "lavfi", "-i", "color=0x961e1e:s=128x64:r=30:d=0.5",
        *_hdr_arguments("arib-std-b67"), upright,
    )  # fmt: skip
    _ffmpeg("-display_rotation", "90", "-i", upright, "-c", "copy", source)
    with video._open_video_clip_quietly(str(source)) as clip:
        assert isinstance(clip.reader, video._HdrVideoReader)
        assert tuple(clip.size) == (64, 128)
        assert clip.get_frame(0).shape == (128, 64, 3)


def test_footage_without_an_hdr_transfer_is_read_as_before(tmp_path):
    source = tmp_path / "wide gamut.mov"
    _ffmpeg(
        "-f", "lavfi", "-i", "color=red:s=64x64:r=30:d=0.5",
        *_hdr_arguments("arib-std-b67", tag="bt2020-10"), source,
    )  # fmt: skip
    with video._open_video_clip_quietly(str(source)) as clip:
        assert not isinstance(clip.reader, video._HdrVideoReader)


def test_tracks_with_different_transfers_are_read_as_before(tmp_path):
    # PyAV and FFmpeg can choose different tracks, so the one MoviePy reads is unknown.
    hdr, source = tmp_path / "hdr.mov", tmp_path / "two tracks.mov"
    _hdr_footage(hdr, "arib-std-b67")
    _ffmpeg(
        "-i", hdr, "-f", "lavfi", "-i", "color=red:s=128x128:r=30:d=1",
        "-map", "0:v", "-map", "1:v", "-c:v:0", "copy",
        "-c:v:1", "libx264", "-pix_fmt:v:1", "yuv420p", source,
    )  # fmt: skip
    with av.open(str(source)) as container:
        assert len(container.streams.video) == 2
    with video._open_video_clip_quietly(str(source)) as clip:
        assert not isinstance(clip.reader, video._HdrVideoReader)


def test_ffmpeg_without_the_hdr_filters_still_reads_the_footage(tmp_path, monkeypatch):
    source = tmp_path / "hdr.mov"
    _hdr_footage(source, "arib-std-b67")
    monkeypatch.setattr(video, "_HDR_TO_SDR_FILTER", "missing_filter={source}")
    with video._open_video_clip_quietly(str(source)) as clip:
        assert clip.get_frame(0.5).shape == (64, 64, 3)
