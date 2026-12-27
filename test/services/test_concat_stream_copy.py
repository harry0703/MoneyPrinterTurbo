"""video_concat_stream_copy: same video as the re-encode, which stays the default."""

import math
import subprocess

import av
import numpy as np
import pytest

from app.models.schema import VideoAspect, VideoConcatMode, VideoParams
from app.services import video


def _ffmpeg(*args):
    subprocess.run(
        [video.utils.get_ffmpeg_binary(), "-nostdin", "-y", "-v", "error", *map(str, args)],
        check=True,
    )


def _make_clip(path, frames=30, rate=30, size="64x64", options=(), filters=video._BT709_VIDEO_FILTER):
    # The picture changes in every frame, so a shifted or lost frame is visible.
    _ffmpeg(
        "-f", "lavfi", "-i", f"testsrc2=s={size}:r={rate},hue=H=n/3", "-frames:v", frames,
        "-vf", filters, "-c:v", "libx264", "-pix_fmt", "yuv420p", *options, path,
    )
    return str(path)


def _make_audio(path, seconds, source="sine=f=220:r=44100"):
    _ffmpeg("-f", "lavfi", "-i", source, "-t", seconds, "-ac", "2", path)
    return str(path)


def _read(path):
    """Return the stream parameters, the frame times and the decoded frames."""
    with av.open(str(path)) as container:
        stream = container.streams.video[0]
        codec = stream.codec_context
        parameters = (
            codec.name, codec.profile, codec.width, codec.height, codec.pix_fmt,
            stream.average_rate, stream.time_base, stream.sample_aspect_ratio, stream.frames,
        )
        frames = list(container.decode(video=0))
        colors = {(f.colorspace, f.color_range) for f in frames}
        return (
            (*parameters, *colors),
            [f.time for f in frames],
            np.stack([f.to_ndarray(format="rgb24") for f in frames]).astype(int),
        )


def _largest_difference(frames, other_frames):
    """Mean color difference (0 to 255) of the frame pair that differs most.

    Neighbouring frames of a test clip differ by 12 to 19.
    """
    return np.abs(frames - other_frames).mean(axis=(1, 2, 3)).max()


def _audio_seconds(path):
    with av.open(str(path)) as container:
        return [float(s.duration * s.time_base) for s in container.streams.audio]


@pytest.fixture(autouse=True)
def ffmpeg_with_setts():
    """An older FFmpeg from ffmpeg_path or IMAGEIO_FFMPEG_EXE always re-encodes."""
    filters = subprocess.run(
        [video.utils.get_ffmpeg_binary(), "-hide_banner", "-bsfs"], capture_output=True, text=True
    ).stdout
    if "setts" not in filters.split():
        pytest.skip("stream copy needs FFmpeg 4.4 or newer")


@pytest.fixture
def commands(monkeypatch):
    monkeypatch.setitem(video.config.app, "video_codec", "libx264")
    monkeypatch.delitem(video.config.app, "video_concat_stream_copy", raising=False)
    recorded = []
    run = video._run_concat_with_heartbeat

    def record(command, output_file):
        recorded.append(command)
        return run(command, output_file)

    monkeypatch.setattr(video, "_run_concat_with_heartbeat", record)
    return recorded


@pytest.fixture
def messages():
    recorded = []
    sink = video.logger.add(lambda message: recorded.append(message.record["message"]))
    yield recorded
    video.logger.remove(sink)


def _is_copy(command):
    return command[command.index("-c") + 1] == "copy" if "-c" in command else False


@pytest.mark.parametrize(
    "narration, seconds, subtitles, bgm, source_count",
    [
        # No subtitles and no sound: the silent narration of the no-voice mode.
        ("anullsrc=r=44100", 2.45, False, False, 3),
        ("sine=f=220:r=44100", 2.45, True, True, 3),
        ("sine=f=220:r=44100", 0.7, False, False, 1),
    ],
)
def test_render_matches_the_reencoded_video(
    tmp_path, monkeypatch, commands, narration, seconds, subtitles, bgm, source_count
):
    monkeypatch.setattr(VideoAspect, "to_resolution", lambda self: (96, 160))
    # Different size, frame rate, codec and B-frame use.
    sources = [
        _make_clip(tmp_path / "a.mp4", 50, 25, "160x90"),
        _make_clip(tmp_path / "b.mp4", 60, "30000/1001", "90x160", ("-bf", "0")),
        _make_clip(tmp_path / "c.mp4", 100, 50, "96x96", ("-c:v", "libx265")),
    ][:source_count]
    voice = _make_audio(tmp_path / "voice.wav", seconds, narration)
    music = _make_audio(tmp_path / "music.wav", seconds, "sine=f=880:r=44100")
    subtitle = tmp_path / "subtitle.srt"
    subtitle.write_text("1\n00:00:00,300 --> 00:00:01,500\nHello\n\n", encoding="utf-8")
    params = VideoParams(
        video_subject="x", subtitle_enabled=subtitles, font_size=20,
        bgm_type="custom" if bgm else "", bgm_volume=0.3,
    )

    results = []
    for stream_copy in (False, True):
        if stream_copy:
            monkeypatch.setitem(video.config.app, "video_concat_stream_copy", True)
        combined = tmp_path / f"combined-{stream_copy}.mp4"
        final = tmp_path / f"final-{stream_copy}.mp4"
        video.combine_videos(
            str(combined), sources, voice, max_clip_duration=1,
            video_concat_mode=VideoConcatMode.sequential,
        )
        assert video.generate_video(
            str(combined), voice, str(subtitle), str(final), params, music if bgm else None
        )
        results.append((_read(combined), _read(final), _audio_seconds(final)))

    assert [_is_copy(command) for command in commands] == [False, True]
    (combined, final, audio), (copied, copied_final, copied_audio) = results
    # A 30 fps video covers the narration to its last started frame.
    frame_count = math.ceil(round(seconds * 30, 6))
    assert copied[1] == pytest.approx([i / 30 for i in range(frame_count)])
    assert copied_audio == audio == pytest.approx([seconds], abs=0.03)
    for expected, actual in ((combined, copied), (final, copied_final)):
        assert actual[0] == expected[0]
        assert actual[1] == expected[1]
        assert _largest_difference(actual[2], expected[2]) < 10
    assert not list(tmp_path.glob("*-clip-*")) + list(tmp_path.glob("stream-copy-*"))


@pytest.mark.parametrize("seconds, frame_count", [(None, 90), (2.0, 60), (2.01, 61), (2.96, 89)])
def test_end_of_the_narration(tmp_path, monkeypatch, commands, seconds, frame_count):
    clip = str(tmp_path / "clip.mp4")
    with video.VideoFileClip(_make_clip(tmp_path / "source.mp4")) as source:
        video._write_videofile_with_codec_fallback(source, clip, "libx264", logger=None, fps=30)
    write = video._write_videofile_with_codec_fallback
    encoder_threads = []

    def record(*args, **kwargs):
        encoder_threads.append(kwargs.get("threads"))
        return write(*args, **kwargs)

    monkeypatch.setattr(video, "_write_videofile_with_codec_fallback", record)
    results = []
    for stream_copy in (False, True):
        monkeypatch.setitem(video.config.app, "video_concat_stream_copy", stream_copy)
        output = tmp_path / f"{stream_copy}.mp4"
        video.concat_video_clips_with_ffmpeg([clip] * 3, str(output), 1, str(tmp_path), seconds)
        results.append(_read(output))
    assert [_is_copy(command) for command in commands] == [False, True]
    reencoded, copied = results
    # Only a clip that has to be cut is encoded, with the requested threads.
    assert encoder_threads == ([1] if frame_count % 30 else [])
    assert len(copied[1]) == frame_count
    assert copied[:2] == reencoded[:2]
    assert _largest_difference(copied[2], reencoded[2]) < 10


def test_many_clips_stay_on_the_frame_grid(tmp_path, monkeypatch, commands):
    # 59 frames are 1.96666... seconds. FFmpeg 4.4 reads 1.967 from the container;
    # a longer sound track has the same effect in every version.
    sound = _make_audio(tmp_path / "sound.wav", 1.98)
    clip = str(tmp_path / "clip.mp4")
    _ffmpeg("-i", _make_clip(tmp_path / "silent.mp4", 59), "-i", sound, "-c:v", "copy", "-c:a", "alac", clip)
    output = tmp_path / "combined.mp4"
    monkeypatch.setitem(video.config.app, "video_concat_stream_copy", True)
    video.concat_video_clips_with_ffmpeg([clip] * 150, str(output), 1, str(tmp_path))
    assert [_is_copy(command) for command in commands] == [True]
    with av.open(str(output)) as container:
        stream = container.streams.video[0]
        times = sorted(p.pts * p.time_base for p in container.demux(stream) if p.pts is not None)
        assert stream.average_rate == 30
    assert len(times) == 150 * 59
    assert [i for i, time in enumerate(times) if time * 30 != i][:3] == []


@pytest.mark.parametrize(
    "changes",
    [
        {"size": "96x64"},
        {"rate": 25},
        {"options": ("-profile:v", "baseline")},
        {"options": ("-video_track_timescale", "90000")},
        {"filters": f"{video._BT709_VIDEO_FILTER},setsar=4/3"},
        {"filters": "null"},
        {"options": ("-pix_fmt", "yuv444p")},
        {"options": ("-c:v", "libx265")},
    ],
    ids=["size", "rate", "profile", "time-base", "sar", "color", "pixel-format", "codec"],
)
def test_different_clips_are_reencoded(tmp_path, monkeypatch, commands, messages, changes):
    clips = [_make_clip(tmp_path / "a.mp4"), _make_clip(tmp_path / "b.mp4", **changes)]
    outputs = [tmp_path / "off.mp4", tmp_path / "on.mp4"]
    for output in outputs:
        video.concat_video_clips_with_ffmpeg(clips, str(output), 1, str(tmp_path), 1.5)
        monkeypatch.setitem(video.config.app, "video_concat_stream_copy", True)
    assert [_is_copy(command) for command in commands] == [False, False]
    assert outputs[0].read_bytes() == outputs[1].read_bytes()
    assert any("re-encoding: stream parameters differ: b.mp4" in m for m in messages)


@pytest.mark.parametrize("timed_out", [False, True])
def test_failed_copy_is_reencoded(tmp_path, monkeypatch, commands, messages, timed_out):
    clips = [_make_clip(tmp_path / f"{name}.mp4") for name in "ab"]
    run = video._run_concat_with_heartbeat

    def fail_to_copy(command, output_file):
        if _is_copy(command) and timed_out:
            commands.append(command)
            raise TimeoutError("time limit")
        if _is_copy(command):
            # FFmpeg can skip a damaged clip and still report success.
            manifest = command[command.index("-i") + 1]
            with open(manifest, encoding="utf-8") as fp:
                first_line = fp.readline()
            with open(manifest, "w", encoding="utf-8") as fp:
                fp.write(first_line)
        return run(command, output_file)

    monkeypatch.setattr(video, "_run_concat_with_heartbeat", fail_to_copy)
    monkeypatch.setitem(video.config.app, "video_concat_stream_copy", True)
    output = tmp_path / "combined.mp4"
    video.concat_video_clips_with_ffmpeg(clips, str(output), 1, str(tmp_path))
    assert [_is_copy(command) for command in commands] == [True, False]
    assert _read(output)[1] == pytest.approx([i / 30 for i in range(60)])
    reason = "time limit" if timed_out else "the copied video does not match its clips"
    assert any(f"re-encoding: {reason}" in m for m in messages)
    assert sorted(p.name for p in tmp_path.iterdir()) == ["a.mp4", "b.mp4", "combined.mp4"]


def test_clips_without_bt709_tags_are_reencoded(tmp_path, monkeypatch, commands, messages):
    # The re-encode converts and tags them; a copy would leave them as they are.
    clip = _make_clip(tmp_path / "a.mp4", filters="null")
    output = tmp_path / "combined.mp4"
    monkeypatch.setitem(video.config.app, "video_concat_stream_copy", True)
    video.concat_video_clips_with_ffmpeg([clip, clip], str(output), 1, str(tmp_path))
    assert [_is_copy(command) for command in commands] == [False]
    assert _read(output)[0][-1] == (1, 1)
    assert any("stream parameters differ: a.mp4" in m for m in messages)


def test_hardware_encoders_are_not_copied(tmp_path, monkeypatch, commands, messages):
    clip = _make_clip(tmp_path / "a.mp4")
    monkeypatch.setitem(video.config.app, "video_codec", "h264_nvenc")
    monkeypatch.setitem(video.config.app, "video_concat_stream_copy", True)
    monkeypatch.setattr(video, "_ffmpeg_encoder_exists", lambda *_args: True)
    monkeypatch.setattr(video, "_runtime_disabled_video_codecs", set())
    video.concat_video_clips_with_ffmpeg([clip], str(tmp_path / "out.mp4"), 1, str(tmp_path))
    assert not _is_copy(commands[0]) and "h264_nvenc" in commands[0]
    assert any("only libx264 clips are copied" in m for m in messages)
