"""Exercise the local fitter with gapless compressed audio, without a provider."""
import subprocess

import numpy as np
import pytest

from app.services import useapi_music
from app.utils import utils


def _ffmpeg(*args):
    return subprocess.run(
        [utils.get_ffmpeg_binary(), "-nostdin", "-v", "error", "-y", *map(str, args)],
        capture_output=True, check=True,
    ).stdout


def _decode(path, rate):
    data = _ffmpeg("-i", path, "-map", "0:a:0", "-ac", "1", "-ar", rate,
                   "-f", "f32le", "-")
    return np.frombuffer(data, dtype="<f4")


@pytest.mark.parametrize("extension,rate,seconds", [
    ("mp3", 24000, 1.008), ("mp3", 44100, 1.008), ("m4a", 48000, 1.008),
    ("wav", 24000, 1.008), ("mp3", 24000, 7.008),
])
def test_fit_repeats_the_decoded_track_to_the_requested_length(
    tmp_path, extension, rate, seconds,
):
    source, output = tmp_path / f"track.{extension}", tmp_path / "fitted.mp3"
    # The original has one intentional gap. MP3/AAC also carry encoder delay:
    # only gaps present in an independent decode should repeat in the export.
    signal = f"aevalsrc='0.35*sin(2*PI*631*t)*not(between(t,0.7,0.82))':s={rate}:d={seconds}"
    _ffmpeg("-f", "lavfi", "-i", signal, source)
    original = source.read_bytes()
    reference = np.resize(_decode(source, rate), 6 * rate)

    useapi_music._fit_to_duration(str(source), str(output), 6.0)

    fitted = _decode(output, rate)
    assert len(fitted) == len(reference)
    window = rate // 100  # 10 ms, independent of the compressed packet size

    def levels(samples):
        frames = samples[:len(samples) // window * window].reshape(-1, window)
        return np.sqrt(np.mean(frames**2, axis=1))

    expected, observed = levels(reference), levels(fitted)
    assert np.all(observed[expected > 0.22] > 0.16)
    assert np.all(observed[expected < 0.005] < 0.04)
    assert source.read_bytes() == original


def test_fitting_cleans_up_the_decoded_track_if_encoding_fails(tmp_path, monkeypatch):
    source = tmp_path / "source.wav"
    _ffmpeg("-f", "lavfi", "-i", "anullsrc=r=44100:cl=mono", "-t", "0.1", source)
    original = subprocess.run

    def fail_encoding(command, **kwargs):
        if "-stream_loop" in command:
            raise subprocess.TimeoutExpired(command, 1)
        return original(command, **kwargs)

    monkeypatch.setattr(useapi_music.subprocess, "run", fail_encoding)
    with pytest.raises(useapi_music.UseAPIMusicError, match="timed out"):
        useapi_music._fit_to_duration(str(source), str(tmp_path / "fitted.mp3"), 1)

    assert list(tmp_path.iterdir()) == [source]
