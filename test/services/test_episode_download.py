"""Offline contracts for the episode download material source."""

import pytest
import yt_dlp

from app.services import episode_download


class FakeYoutubeDL:
    def __init__(self, opts, responses):
        self.opts = opts
        self.responses = responses
        self.calls = []

    def __enter__(self):
        return self

    def __exit__(self, *exc_info):
        return False

    def extract_info(self, url, download=False):
        self.calls.append((url, download))
        response = self.responses.pop(0)
        if isinstance(response, Exception):
            raise response
        return response

    def prepare_filename(self, info):
        return info.get("_prepared_filename", "")


def _patch_ydl(monkeypatch, responses):
    created = []

    def factory(opts):
        ydl = FakeYoutubeDL(opts, responses)
        created.append(ydl)
        return ydl

    monkeypatch.setattr(episode_download.yt_dlp, "YoutubeDL", factory)
    return created


def test_list_episodes_parses_entries(monkeypatch):
    listing = {
        "entries": [
            {"id": "abc123", "title": "Episode One", "url": "https://x/abc123", "duration": 600},
            {"id": "def456", "title": "", "url": None, "duration": None},
            None,
        ]
    }
    _patch_ydl(monkeypatch, [listing])

    episodes = episode_download.list_episodes("https://www.youtube.com/playlist?list=X")

    assert episodes == [
        {"id": "abc123", "title": "Episode One", "url": "https://x/abc123", "duration": 600},
        {"id": "def456", "title": "def456", "url": "def456", "duration": None},
    ]


def test_list_episodes_empty_url_raises():
    with pytest.raises(episode_download.EpisodeDownloadError):
        episode_download.list_episodes("  ")


def test_list_episodes_no_entries_raises(monkeypatch):
    _patch_ydl(monkeypatch, [{"entries": []}])
    with pytest.raises(episode_download.EpisodeDownloadError, match="No episodes found"):
        episode_download.list_episodes("https://example.com/playlist")


def test_list_episodes_wraps_download_error(monkeypatch):
    _patch_ydl(monkeypatch, [yt_dlp.utils.DownloadError("boom")])
    with pytest.raises(episode_download.EpisodeDownloadError, match="Failed to list episodes"):
        episode_download.list_episodes("https://example.com/playlist")


def test_download_episodes_resolves_requested_download(monkeypatch, tmp_path):
    listing = {"entries": [{"id": "abc123", "title": "Ep: One/2?", "url": "https://x/abc123"}]}
    target = tmp_path / "Ep_One_2__abc123.mp4"
    target.write_bytes(b"video")
    responses = [
        listing,
        {"requested_downloads": [{"filepath": str(target)}]},
    ]
    created = _patch_ydl(monkeypatch, responses)
    monkeypatch.setattr(episode_download, "episodes_dir", lambda: str(tmp_path))

    paths = episode_download.download_episodes("https://x/playlist", ["abc123"])

    assert paths == [str(target)]
    assert created[1].opts["outtmpl"].startswith(str(tmp_path))
    assert created[1].opts["outtmpl"].endswith("__abc123.%(ext)s")


def test_download_episodes_falls_back_to_prepare_filename(monkeypatch, tmp_path):
    listing = {"entries": [{"id": "abc123", "title": "Episode", "url": "https://x/abc123"}]}
    target = tmp_path / "Episode__abc123.mp4"
    target.write_bytes(b"video")
    responses = [
        listing,
        {"_prepared_filename": str(target)},
    ]
    _patch_ydl(monkeypatch, responses)
    monkeypatch.setattr(episode_download, "episodes_dir", lambda: str(tmp_path))

    paths = episode_download.download_episodes("https://x/playlist", ["abc123"])

    assert paths == [str(target)]


def test_download_episodes_unknown_id_raises(monkeypatch, tmp_path):
    listing = {"entries": [{"id": "abc123", "title": "Episode", "url": "https://x/abc123"}]}
    _patch_ydl(monkeypatch, [listing])
    monkeypatch.setattr(episode_download, "episodes_dir", lambda: str(tmp_path))

    with pytest.raises(episode_download.EpisodeDownloadError, match="No episodes were downloaded"):
        episode_download.download_episodes("https://x/playlist", ["missing"])


def test_download_episodes_requires_selection():
    with pytest.raises(episode_download.EpisodeDownloadError, match="No episodes selected"):
        episode_download.download_episodes("https://x/playlist", [])


def test_download_episodes_wraps_download_error(monkeypatch, tmp_path):
    listing = {"entries": [{"id": "abc123", "title": "Episode", "url": "https://x/abc123"}]}
    _patch_ydl(monkeypatch, [listing, yt_dlp.utils.DownloadError("network down")])
    monkeypatch.setattr(episode_download, "episodes_dir", lambda: str(tmp_path))

    with pytest.raises(episode_download.EpisodeDownloadError, match="Failed to download episode abc123"):
        episode_download.download_episodes("https://x/playlist", ["abc123"])


def test_download_episodes_missing_file_raises(monkeypatch, tmp_path):
    listing = {"entries": [{"id": "abc123", "title": "Episode", "url": "https://x/abc123"}]}
    _patch_ydl(monkeypatch, [listing, {"requested_downloads": [{"filepath": "/gone/x.mp4"}]}])
    monkeypatch.setattr(episode_download, "episodes_dir", lambda: str(tmp_path))

    with pytest.raises(episode_download.EpisodeDownloadError, match="Downloaded file missing"):
        episode_download.download_episodes("https://x/playlist", ["abc123"])
