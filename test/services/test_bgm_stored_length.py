import os
import subprocess
from unittest.mock import patch

import numpy as np
import pytest

from app.models.schema import VideoParams
from app.services import video
from app.utils import utils

# A quiet first second takes few bits, so the length that FFmpeg estimates from the
# start of the file is much longer than the three seconds that the music plays.
_MUSIC = (
    "aevalsrc='if(lt(t,1),0,0.4*sin(2*PI*440*t)+0.2*(random(0)-0.5))'"
    ":duration=3:sample_rate=44100"
)


def _ffmpeg(*args, **kwargs):
    command = [utils.get_ffmpeg_binary(), "-nostdin", "-v", "error", "-y"]
    return subprocess.run([*command, *map(str, args)], check=True, **kwargs)


def _render(tmp_path, music):
    """Render an 8 second video; return its sound and the music file that was opened."""
    footage, speech, output = (
        tmp_path / name for name in ("input.mp4", "speech.wav", "final.mp4")
    )
    _ffmpeg("-f", "lavfi", "-i", "color=red:s=64x64:r=10:d=8", "-pix_fmt", "yuv420p", footage)
    _ffmpeg("-f", "lavfi", "-i", "anullsrc=r=44100:cl=mono", "-t", 8, speech)
    params = VideoParams(
        video_subject="Music", subtitle_enabled=False, bgm_type="custom",
        bgm_file=str(music), bgm_volume=1.0, n_threads=1,
    )
    with (
        patch.object(video, "get_bgm_file", return_value=str(music)),
        patch.object(video, "AudioFileClip", wraps=video.AudioFileClip) as open_audio,
    ):
        assert video.generate_video(str(footage), str(speech), "", str(output), params)
    decoded = _ffmpeg(
        "-i", output, "-f", "f32le", "-ac", 1, "-ar", 44100, "-", stdout=subprocess.PIPE
    )
    return np.frombuffer(decoded.stdout, dtype="<f4"), open_audio.call_args.args[0]


def _rms(samples, start, end):
    window = samples[int(start * 44100) : int(end * 44100)]
    return float(np.sqrt(np.mean(window * window)))


@pytest.mark.parametrize(
    "name, encoder",
    [
        ("music.aac", ["-c:a", "aac", "-f", "adts"]),
        ("music.mp3", ["-c:a", "libmp3lame", "-q:a", "2", "-f", "mp3"]),
        ("music.flac", ["-c:a", "flac", "-f", "flac"]),
    ],
)
def test_music_without_a_stored_length_is_looped_without_gaps(tmp_path, name, encoder):
    music = tmp_path / name
    # A pipe cannot be rewound, so the encoder cannot store the length at the end.
    with music.open("wb") as output:
        _ffmpeg("-f", "lavfi", "-i", _MUSIC, *encoder, "pipe:1", stdout=output)
    uploaded = music.read_bytes()

    samples, opened = _render(tmp_path, music)

    first_pass = _rms(samples, 1.2, 2.8)
    assert first_pass > 0.1
    assert _rms(samples, 4.2, 4.9) == pytest.approx(first_pass, rel=0.2)
    assert not os.path.exists(opened), "the decoded copy must be removed"
    assert music.read_bytes() == uploaded


@pytest.mark.parametrize(
    "name, encoder",
    [
        ("music.wav", []),
        ("music.m4a", ["-c:a", "aac"]),
        ("music.mp3", ["-c:a", "libmp3lame", "-q:a", "2"]),
    ],
)
def test_music_with_a_stored_length_is_opened_as_it_is(tmp_path, name, encoder):
    music = tmp_path / name
    _ffmpeg("-f", "lavfi", "-i", _MUSIC, *encoder, music)

    samples, opened = _render(tmp_path, music)

    assert opened == str(music)
    assert _rms(samples, 4.2, 4.9) == pytest.approx(_rms(samples, 1.2, 2.8), rel=0.2)
    assert sorted(path.name for path in tmp_path.iterdir()) == sorted(
        ["final.mp4", "input.mp4", "speech.wav", name]
    )


def test_mp3_loop_keeps_the_recorded_pause_without_repeating_encoder_padding(tmp_path):
    music = tmp_path / "loop.mp3"
    # A 1.008 s loop with 50 ms of intentional silence at the end.
    _ffmpeg(
        "-f", "lavfi", "-i", "sine=frequency=400:sample_rate=24000:duration=0.958",
        "-af", "apad=whole_dur=1.008", "-c:a", "libmp3lame", music,
    )
    uploaded = music.read_bytes()

    samples, opened = _render(tmp_path, music)

    assert opened == str(music)
    assert music.read_bytes() == uploaded
    level = _rms(samples, 0.2, 0.3)
    assert level > 0.04
    for repeat in (1, 4):
        start = repeat * 1.008
        assert _rms(samples, start - 0.020, start - 0.010) < level * 0.1
        assert _rms(samples, start + 0.010, start + 0.020) == pytest.approx(level, rel=0.2)
