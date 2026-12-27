import os
import subprocess

import numpy as np
import pytest
from moviepy import AudioFileClip

from app.models.schema import VideoParams
from app.services import task, voice
from app.utils import utils

# Two seconds of noise, a pause, and a tone as the last word. The pause takes few
# bits, so the length that FFmpeg estimates from the start ends before the tone.
_NARRATION = (
    "aevalsrc='if(lt(t,2),random(0)-0.5,if(lt(t,5),0,0.5*sin(2*PI*440*t)))'"
    ":duration=6:sample_rate=44100"
)
_NARRATION_SECONDS = 6
_VBR_MP3 = ["-c:a", "libmp3lame", "-q:a", "4"]


def _encode_narration(path, *encoder, streamed=False):
    command = [utils.get_ffmpeg_binary(), "-nostdin", "-v", "error", "-y"]
    command += ["-f", "lavfi", "-i", _NARRATION, *encoder]
    if not streamed:
        subprocess.run([*command, str(path)], check=True)
        return
    # A pipe cannot be rewound, so the encoder cannot store the length at the end.
    with path.open("wb") as output:
        subprocess.run([*command, "pipe:1"], check=True, stdout=output)


@pytest.fixture
def task_dir(tmp_path, monkeypatch):
    monkeypatch.setattr(task.utils, "task_dir", lambda sub_dir="": str(tmp_path))
    return tmp_path


def _generate_audio(source):
    params = VideoParams(video_subject="tides", custom_audio_file=str(source))
    return task.generate_audio("custom-audio-length", params, "script")


def _assert_whole_narration_is_used(source, task_dir):
    assert voice.get_audio_duration(str(source)) < _NARRATION_SECONDS - 1
    uploaded = source.read_bytes()

    audio_file, duration, sub_maker = _generate_audio(source)

    assert duration == pytest.approx(_NARRATION_SECONDS, abs=0.1)
    assert sub_maker is None
    # The video steps open the returned file like this.
    with AudioFileClip(audio_file) as narration:
        assert narration.duration == pytest.approx(_NARRATION_SECONDS, abs=0.1)
        last_word = narration.get_frame(np.arange(5.4, 5.8, 1 / 44100))
    assert np.abs(last_word).max() > 0.3
    assert os.path.dirname(audio_file) == str(task_dir)
    assert source.read_bytes() == uploaded


@pytest.mark.parametrize(
    "name, encoder",
    [
        ("voice.aac", ["-c:a", "aac", "-f", "adts"]),
        ("voice.mp3", [*_VBR_MP3, "-f", "mp3"]),
        ("voice.flac", ["-c:a", "flac", "-f", "flac"]),
    ],
)
def test_custom_audio_without_a_stored_length_is_used_whole(task_dir, name, encoder):
    source = task_dir / name
    _encode_narration(source, *encoder, streamed=True)
    _assert_whole_narration_is_used(source, task_dir)


def test_custom_audio_joined_from_mp3_files_is_used_whole(task_dir):
    parts = []
    for name, part in (("1.mp3", "atrim=end=2"), ("2.mp3", "atrim=start=2")):
        _encode_narration(task_dir / name, "-af", part, *_VBR_MP3)
        parts.append((task_dir / name).read_bytes())
    source = task_dir / "voice.mp3"
    source.write_bytes(b"".join(parts))
    _assert_whole_narration_is_used(source, task_dir)


@pytest.mark.parametrize(
    "name, encoder",
    [
        ("voice.wav", []),
        ("voice.m4a", ["-c:a", "aac"]),
        ("voice.mp3", _VBR_MP3),
        # The cover is a video stream, and it ends right at the start.
        (
            "cover.mp3",
            [
                "-f", "lavfi", "-i", "color=red:size=64x64:rate=1:duration=1",
                "-map", "0:a", "-map", "1:v", "-disposition:v", "attached_pic",
                *_VBR_MP3,
            ],
        ),
    ],
)  # fmt: skip
def test_custom_audio_with_a_stored_length_is_used_as_it_is(task_dir, name, encoder):
    source = task_dir / name
    _encode_narration(source, *encoder)

    audio_file, duration, _ = _generate_audio(source)

    assert audio_file == os.path.realpath(source)
    assert duration == pytest.approx(_NARRATION_SECONDS, abs=0.1)
    assert [path.name for path in task_dir.iterdir()] == [name]


@pytest.mark.parametrize(
    "step, failure",
    [("_run_tts_ffmpeg", None), ("_publish_tts_ffmpeg_output", False)],
)
def test_custom_audio_is_kept_when_ffmpeg_cannot_decode_it(
    task_dir, monkeypatch, step, failure
):
    source = task_dir / "voice.aac"
    _encode_narration(source, "-c:a", "aac", "-f", "adts", streamed=True)
    monkeypatch.setattr(voice, step, lambda *_: failure)

    audio_file, duration, _ = _generate_audio(source)

    assert audio_file == os.path.realpath(source)
    assert duration > 0
