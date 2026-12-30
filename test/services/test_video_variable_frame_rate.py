import subprocess
from contextlib import nullcontext
from fractions import Fraction
from types import SimpleNamespace

import av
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


@pytest.fixture
def short_video_with_long_audio(tmp_path):
    source = tmp_path / "red.mp4"
    _ffmpeg(
        "-f", "lavfi", "-i", "color=red:s=64x64:r=30:d=0.4",
        "-f", "lavfi", "-i", "anullsrc=r=48000:cl=mono:d=1.5",
        "-c:a", "aac", source,
    )  # fmt: skip
    return source


@pytest.mark.parametrize("audio, duration", [(False, 0.4), (True, 1.5)])
def test_only_discarded_audio_is_excluded_from_clip_duration(
    short_video_with_long_audio, audio, duration
):
    clip = video._open_video_clip_quietly(str(short_video_with_long_audio), audio=audio)
    try:
        assert clip.duration == clip.end == clip.reader.duration == pytest.approx(duration)
        assert clip.fps == clip.reader.fps == 30
        assert clip.reader.n_frames == int(duration * 30)
    finally:
        video.close_clip(clip)


@pytest.mark.parametrize(
    "rate, picture_duration, frames, audio_duration",
    [
        ("24000/1001", 3.79, 91, 1),  # MoviePy reports 3.80 s for 3.795458 s
        ("30", 8.16, 245, 1),  # the container rounds 245/30 s up to 8166667 us
        ("30", 8.16, 245, 9),  # int(float(245/30) * 30) loses the last frame
    ],
)
def test_discarding_audio_keeps_the_last_picture(
    tmp_path, rate, picture_duration, frames, audio_duration
):
    source = tmp_path / "last-frame.mp4"
    _ffmpeg(
        "-f", "lavfi", "-i", f"color=red:s=64x64:r={rate}:d={picture_duration}",
        "-f", "lavfi", "-i", f"anullsrc=r=48000:cl=mono:d={audio_duration}",
        "-vf", f"drawbox=0:0:64:64:color=blue:t=fill:enable='eq(n,{frames - 1})'",
        "-c:a", "aac", source,
    )  # fmt: skip
    with video._open_video_clip_quietly(str(source)) as clip:
        if audio_duration < picture_duration:
            assert clip.duration == clip.reader.ffmpeg_duration
        assert clip.reader.n_frames == frames
        # MoviePy writes int(duration * output_fps) frames.
        last_frame = int(clip.duration * video.fps) - 1
        assert _color(clip, last_frame / video.fps) == "blue"


@pytest.mark.parametrize("frames", [1, 10])
def test_sequential_video_keeps_the_last_frame_when_duration_rounds_down(
    tmp_path, monkeypatch, frames
):
    blue, red, speech, output = (
        tmp_path / name for name in ("blue.mp4", "red.mp4", "speech.wav", "combined.mp4")
    )
    _ffmpeg("-f", "lavfi", "-i", "color=blue:s=64x64:r=30", "-frames:v", frames, blue)
    _ffmpeg("-f", "lavfi", "-i", "color=red:s=64x64:r=30:d=1", red)
    _ffmpeg("-f", "lavfi", "-i", "anullsrc=r=48000:cl=mono:d=1", speech)
    monkeypatch.setitem(video.config.app, "video_codec", "libx264")
    monkeypatch.setattr(VideoAspect, "to_resolution", lambda self: (64, 64))
    video.combine_videos(
        str(output), [str(blue), str(red)], str(speech),
        video_aspect=VideoAspect.square, video_concat_mode=VideoConcatMode.sequential,
        max_clip_duration=5, threads=1,
    )  # fmt: skip
    # MoviePy reports 0.03 or 0.33 seconds, enough for only 0 or 9 frames.
    with VideoFileClip(str(output), audio=False) as rendered:
        assert _color(rendered, (frames - 1) / 30) == "blue"
        assert _color(rendered, frames / 30) == "red"


def test_sequential_video_switches_at_the_last_picture(
    tmp_path, monkeypatch, short_video_with_long_audio
):
    blue, speech, output = (
        tmp_path / name for name in ("blue.mp4", "speech.wav", "combined.mp4")
    )
    _ffmpeg("-f", "lavfi", "-i", "color=blue:s=64x64:r=30:d=0.8", blue)
    _ffmpeg("-f", "lavfi", "-i", "anullsrc=r=48000:cl=mono:d=1", speech)
    monkeypatch.setitem(video.config.app, "video_codec", "libx264")
    video.combine_videos(
        str(output), [str(short_video_with_long_audio), str(blue)], str(speech),
        video_aspect=VideoAspect.square, video_concat_mode=VideoConcatMode.sequential,
        max_clip_duration=5, threads=1,
    )  # fmt: skip
    with VideoFileClip(str(output), audio=False) as rendered:
        assert [_color(rendered, t) for t in (0.3, 0.5, 0.9)] == ["red", "blue", "blue"]


@pytest.mark.parametrize(
    "stream_fields, has_audio, container_fields, expected",
    [
        ({"start_time": 36}, True, {}, 0.6),  # picture starts 0.2 s late
        ({}, False, {}, 1.5),
        ({}, True, {"start_time": None}, 1.5),
        ({}, True, {"duration": None}, 1.5),
        ({"start_time": None}, True, {}, 1.5),
        ({"time_base": None}, True, {}, 1.5),
        ({"duration": None}, True, {}, 1.5),
        ({"duration": 11}, True, {}, 1.5),  # too short for the 12 frames
        ({"duration": 60}, True, {}, 1.5),  # never extend the clip
    ],
)
def test_video_timing_respects_offsets_and_unreliable_durations(
    monkeypatch, stream_fields, has_audio, container_fields, expected
):
    stream = SimpleNamespace(
        start_time=30, time_base=Fraction(1, 30), duration=12, frames=12, guessed_rate=30
    )
    vars(stream).update(stream_fields)
    streams = SimpleNamespace(best=lambda kind: stream, audio=[object()] if has_audio else [])
    container = SimpleNamespace(streams=streams, start_time=1_000_000, duration=1_500_000)
    vars(container).update(container_fields)
    monkeypatch.setattr(av, "open", lambda path: nullcontext(container))
    reader = SimpleNamespace(duration=1.5, fps=24, n_frames=36)
    clip = SimpleNamespace(reader=reader, audio=None, duration=1.5, end=1.5, fps=24)
    monkeypatch.setattr(video, "VideoFileClip", lambda path, audio: clip)

    video._open_video_clip_quietly("source.mp4")
    assert clip.duration == clip.end == reader.duration == pytest.approx(expected)
    assert clip.fps == reader.fps == 30
    assert reader.n_frames == int(expected * 30)


def test_failed_video_probe_keeps_moviepy_timing(monkeypatch):
    def fail(path):
        raise OSError("cannot read stream metadata")

    monkeypatch.setattr(av, "open", fail)
    reader = SimpleNamespace(duration=1.5, fps=24, n_frames=36)
    clip = SimpleNamespace(reader=reader, audio=None, duration=1.5, end=1.5, fps=24)
    monkeypatch.setattr(video, "VideoFileClip", lambda path, audio: clip)

    video._open_video_clip_quietly("source.mp4")
    assert clip.duration == clip.end == reader.duration == 1.5
    assert clip.fps == reader.fps == 24
    assert reader.n_frames == 36
