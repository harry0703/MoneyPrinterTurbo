import subprocess

import pytest
from moviepy import VideoFileClip

from app.models.schema import VideoAspect, VideoConcatMode
from app.services import video
from app.utils import utils


def _ffmpeg(*args):
    command = [utils.get_ffmpeg_binary(), "-nostdin", "-v", "error", "-y", *args]
    subprocess.run([str(arg) for arg in command], check=True)


def _screen_recording(path):
    # Like a screen recording: few frames while nothing moves (red, 0-2 s),
    # then 30 per second (blue, 2-4 s). The average is 17.5 fps.
    _ffmpeg(
        "-f", "lavfi", "-i", "color=red:s=64x64:r=5:d=2",
        "-f", "lavfi", "-i", "color=blue:s=64x64:r=30:d=2",
        "-filter_complex", "[0][1]concat=n=2,settb=1/90000[v]",
        "-map", "[v]", "-fps_mode", "vfr", "-pix_fmt", "yuv420p", path,
    )  # fmt: skip


def _color(clip, seconds):
    red, _, blue = (int(value) for value in clip.get_frame(seconds)[32, 32])
    return "red" if red > blue else "blue"


def test_variable_frame_rate_footage_keeps_its_timeline(tmp_path):
    source = tmp_path / "screen recording.mp4"
    _screen_recording(source)
    clip = video._open_video_clip_quietly(str(source))
    try:
        assert clip.duration == pytest.approx(4, abs=0.05)
        # 3.5 then 1.0 also covers the reader restarting at an earlier time.
        assert [_color(clip, t) for t in (0.5, 1.8, 2.3, 3.5, 1.0)] == [
            "red", "red", "blue", "blue", "red",
        ]  # fmt: skip
    finally:
        video.close_clip(clip)


def test_uneven_timestamps_keep_the_average_frame_rate(tmp_path):
    # FFmpeg reports 90k tbr for this file but still decodes about 30 frames
    # per second, so the reader must not use the tbr value.
    source = tmp_path / "uneven.mp4"
    _ffmpeg(
        "-f", "lavfi", "-i", "color=red:s=64x64:r=30:d=2",
        "-f", "lavfi", "-i", "color=blue:s=64x64:r=30:d=2",
        "-filter_complex",
        "[0][1]concat=n=2,settb=1/90000,setpts='PTS+random(0)*1500'[v]",
        "-map", "[v]", "-fps_mode", "vfr", "-enc_time_base", "1/90000",
        "-pix_fmt", "yuv420p", source,
    )  # fmt: skip
    clip = video._open_video_clip_quietly(str(source))
    try:
        assert clip.fps == pytest.approx(30, abs=1)
        assert [_color(clip, t) for t in (1.8, 2.3)] == ["red", "blue"]
    finally:
        video.close_clip(clip)


def test_combined_video_plays_variable_frame_rate_footage_at_normal_speed(
    tmp_path, monkeypatch
):
    source, speech, output = (
        tmp_path / name for name in ("source.mp4", "speech.wav", "combined.mp4")
    )
    _screen_recording(source)
    _ffmpeg("-f", "lavfi", "-i", "sine=frequency=220:duration=3.5", speech)
    monkeypatch.setitem(video.config.app, "video_codec", "libx264")
    video.combine_videos(
        str(output), [str(source)], str(speech), video_aspect=VideoAspect.square,
        video_concat_mode=VideoConcatMode.sequential, max_clip_duration=5, threads=1,
    )  # fmt: skip
    with VideoFileClip(str(output), audio=False) as rendered:
        assert [_color(rendered, t) for t in (1.8, 2.3, 3.3)] == ["red", "blue", "blue"]
