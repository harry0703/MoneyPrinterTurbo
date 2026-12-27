"""Bounded, session-owned caching for small audio previews."""

from pathlib import Path

MAX_CACHED_AUDIO_BYTES = 8 * 1024 * 1024


def read_audio_preview(path, cached=None):
    """Return file bytes and a single replaceable cache entry.

    The caller validates the source path. Revalidate its metadata on every
    read; never keep large audio or video payloads in this cache.
    """
    source = Path(path)
    stat = source.stat()
    signature = (
        str(source), stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns,
        stat.st_ctime_ns,
    )
    if cached is not None and cached[0] == signature:
        return cached[1], cached
    data = source.read_bytes()
    if len(data) == stat.st_size and len(data) <= MAX_CACHED_AUDIO_BYTES:
        return data, (signature, data)
    return data, None
