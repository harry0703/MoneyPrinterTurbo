from pathlib import Path
from unittest.mock import Mock
import wave

import pytest

from app.services import voice


def write_pcm(target, frames=2400):
    with wave.open(str(target), "wb") as writer:
        writer.setnchannels(1)
        writer.setsampwidth(2)
        writer.setframerate(24000)
        writer.writeframes(b"\x01\x00" * frames)


def test_pause_uses_pcm_frames_without_probing_silence(tmp_path, monkeypatch):
    def synthesize(**kwargs):
        write_pcm(kwargs["voice_file"])
        maker = voice.ensure_legacy_submaker_fields(voice.SubMaker())
        return voice.populate_legacy_submaker_with_full_text(maker, kwargs["text"], 0.1)

    probe = Mock(wraps=voice.AudioFileClip)
    monkeypatch.setattr(voice, "_single_tts", synthesize)
    monkeypatch.setattr(voice, "AudioFileClip", probe)
    output = tmp_path / "narration.wav"
    maker = voice.tts("[pause: 0.1234s] Hello", "en-US-JennyNeural", 1.0, str(output))

    pause_frames = round(0.1234 * 24000)
    with wave.open(str(output), "rb") as audio:
        assert audio.getnframes() == pause_frames + 2400
        assert audio.readframes(pause_frames) == b"\x00\x00" * pause_frames
        assert audio.readframes(1) != b"\x00\x00"
    assert maker.offset[0][0] == int(pause_frames / 24000 * 10_000_000)
    probe.assert_not_called()


@pytest.mark.parametrize("failure", ["failed", "write_error", "invalid", "header_only"])
def test_failed_pause_stops_before_synthesizing_the_next_segment(tmp_path, monkeypatch, failure):
    def broken_pause(duration, filename):
        if failure == "failed":
            return False
        if failure == "write_error":
            raise OSError("no space left on device")
        if failure == "invalid":
            Path(filename).write_bytes(b"not a WAV")
        else:
            write_pcm(filename, frames=0)
        return True

    synthesize = Mock(return_value=None)
    monkeypatch.setattr(voice, "_single_tts", synthesize)
    monkeypatch.setattr(voice, "generate_silent_audio", broken_pause)
    output = tmp_path / "narration.mp3"
    output.write_bytes(b"previous narration")

    assert voice.tts("[pause: 1s] Hello", "en-US-JennyNeural", 1.0, str(output)) is None
    synthesize.assert_not_called()
    assert output.read_bytes() == b"previous narration"


@pytest.mark.parametrize("bad_chunk", ["missing", "empty", "invalid", "header_only", "truncated"])
@pytest.mark.parametrize("existing", [False, True])
def test_concat_requires_every_audio_chunk(tmp_path, bad_chunk, existing):
    good = tmp_path / "good.wav"
    bad = tmp_path / "bad.wav"
    output = tmp_path / "narration.wav"
    write_pcm(good)
    if bad_chunk == "empty":
        bad.write_bytes(b"")
    elif bad_chunk == "invalid":
        bad.write_bytes(b"not audio")
    elif bad_chunk == "header_only":
        write_pcm(bad, frames=0)
    elif bad_chunk == "truncated":
        write_pcm(bad)
        bad.write_bytes(bad.read_bytes()[:-2])
    if existing:
        output.write_bytes(b"previous complete narration")
    assert voice._concat_audio_files([str(good), str(bad)], str(output)) is False
    assert output.read_bytes() == b"previous complete narration" if existing else not output.exists()


def test_pause_tts_propagates_lost_chunk_without_replaying_synthesis(tmp_path, monkeypatch):
    calls = []

    def synthesize(**kwargs):
        calls.append(kwargs["text"])
        write_pcm(kwargs["voice_file"])
        maker = voice.ensure_legacy_submaker_fields(voice.SubMaker())
        return voice.populate_legacy_submaker_with_full_text(maker, kwargs["text"], 0.1)

    original_concat = voice._concat_audio_files

    def lose_last_chunk(files, output):
        Path(files[-1]).unlink()
        return original_concat(files, output)

    monkeypatch.setattr(voice, "_single_tts", synthesize)
    monkeypatch.setattr(voice, "_concat_audio_files", lose_last_chunk)
    output = tmp_path / "narration.mp3"
    output.write_bytes(b"previous complete narration")
    assert voice.tts("First [pause: 0.1s] Last", "en-US-JennyNeural", 1.0, str(output)) is None
    assert calls == ["First", "Last"]
    assert output.read_bytes() == b"previous complete narration"
