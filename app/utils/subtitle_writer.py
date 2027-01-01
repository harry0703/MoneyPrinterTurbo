"""Stage subtitle artifacts beside their destination before publication."""
from contextlib import contextmanager
from io import StringIO
import os
import re
import tempfile

from loguru import logger

from app.utils.subtitle_reader import iter_subtitle_cues


@contextmanager
def staged_subtitle_file(destination):
    descriptor, staged = tempfile.mkstemp(
        prefix=".subtitle-", suffix=".srt",
        dir=os.path.dirname(os.path.abspath(destination)),
    )
    os.close(descriptor)
    try:
        yield staged
    finally:
        try:
            os.remove(staged)
        except FileNotFoundError:
            pass
        except OSError as cleanup_error:
            logger.warning(f"failed to remove temporary subtitle: {cleanup_error}")


def has_subtitle_cue(content) -> bool:
    """Return True when the body carries at least one SRT cue with positive duration.

    An SRT body without a complete timestamp timing line holds no caption any player
    can display, so a publication built from it is a failed write rather than a
    valid empty result.
    """
    timestamp = r"[0-9]{2,}:[0-5][0-9]:[0-5][0-9],[0-9]{3}"
    header = re.compile(rf"\s*({timestamp})\s+-->\s+({timestamp})(?:\s+.*)?\s*")
    # Use the reader's cue boundaries but keep stricter timestamps for publication.
    source = StringIO(str(content or "").removeprefix("\ufeff"), newline=None)
    for timing, _ in iter_subtitle_cues(source):
        match = header.fullmatch(timing.group(0))
        if not match:
            continue
        # Only the hours vary in width. Pad them before comparing timestamps.
        start, end = match.groups()
        width = max(len(start), len(end))
        if start.zfill(width) < end.zfill(width):
            return True
    return False


def write_subtitle_file(destination, content) -> bool:
    """Publish a complete subtitle file without destroying existing captions.

    Every other caption publication site validates the artifact it is about to
    replace: ``voice._write_subtitle_items`` re-parses the staged file and
    ``task.generate_subtitle`` requires parseable cues before ``os.replace``.
    Publishing an empty body would silently delete the captions already stored
    at ``destination``, which is the exact outcome those checks exist to
    prevent, so the same rule is enforced once here for every caller.

    Returns ``True`` after a successful replacement, and ``False`` when nothing
    was published because the body held no cue.
    """
    if not has_subtitle_cue(content):
        logger.warning(
            f"refusing to publish a subtitle file without cues: path={destination}"
        )
        return False

    with staged_subtitle_file(destination) as staged:
        # Translating CRLF again on Windows would insert blank lines inside cues.
        with open(staged, "w", encoding="utf-8", newline="") as output:
            output.write(content)
        os.replace(staged, destination)
    return True
