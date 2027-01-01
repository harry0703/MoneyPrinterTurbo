"""Read SRT cue boundaries before adapting them to MoviePy timing tuples."""
import os
import re


_TIMESTAMP = r"[0-9]+:[0-9]+:[0-9]+,[0-9]+"
_HEADER = re.compile(rf"({_TIMESTAMP})\s*-->\s*({_TIMESTAMP})(?:\s+.*)?")


def _read_cues(filename):
    if not filename or not os.path.isfile(filename):
        return

    with open(filename, "r", encoding="utf-8-sig") as f:
        yield from iter_subtitle_cues(f)


def iter_subtitle_cues(source):
    """Yield nonempty cues from lines of SRT, keeping timing examples in the text."""
    header = None
    lines = []
    for line in source:
        if header is None:
            header = _HEADER.fullmatch(line.strip())
        elif line.strip():
            lines.append(line)
        else:
            if lines:
                yield header, "".join(lines).strip()
            header = None
            lines = []

    if header is not None and lines:
        yield header, "".join(lines).strip()


def file_to_subtitles(filename):
    return [
        (index, header.group(0), text)
        for index, (header, text) in enumerate(_read_cues(filename), start=1)
    ]


def moviepy_subtitles(filename):
    """Convert only cue headers; timestamp-bearing text remains caption text."""
    from moviepy.tools import convert_to_seconds

    cues = []
    for header, text in _read_cues(filename):
        start, end = header.groups()
        cues.append(((convert_to_seconds(start), convert_to_seconds(end)), text))
    return cues
