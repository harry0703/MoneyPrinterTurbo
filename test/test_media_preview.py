from pathlib import Path
from unittest.mock import patch

import pytest

from webui.features.audio import media_preview


def test_audio_preview_reuses_unchanged_bytes_and_invalidates_on_change(tmp_path):
    song = tmp_path / "song.wav"
    song.write_bytes(b"first")
    data, cache = media_preview.read_audio_preview(song)
    assert data == b"first"
    with patch.object(Path, "read_bytes", side_effect=AssertionError("unexpected read")):
        same, same_cache = media_preview.read_audio_preview(song, cache)
    assert same is data
    assert same_cache is cache
    song.write_bytes(b"replacement")
    assert media_preview.read_audio_preview(song, cache)[0] == b"replacement"
    song.unlink()
    with pytest.raises(FileNotFoundError):
        media_preview.read_audio_preview(song, cache)


def test_audio_preview_cache_is_bounded_and_path_specific(tmp_path, monkeypatch):
    monkeypatch.setattr(media_preview, "MAX_CACHED_AUDIO_BYTES", 4)
    first = tmp_path / "first.wav"
    second = tmp_path / "second.wav"
    first.write_bytes(b"abcd")
    second.write_bytes(b"large")
    _, cache = media_preview.read_audio_preview(first)
    assert cache is not None
    assert media_preview.read_audio_preview(second, cache) == (b"large", None)
