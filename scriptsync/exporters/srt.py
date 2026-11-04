"""Export the parts (or subtitle-sized chunks of them) as an SRT file."""

from __future__ import annotations

from pathlib import Path
from typing import Optional

from ..models import Timeline


def srt_time(seconds: float) -> str:
    """Format seconds as an SRT timestamp HH:MM:SS,mmm."""
    ms = max(0, int(round(seconds * 1000)))
    h, rem = divmod(ms, 3_600_000)
    m, rem = divmod(rem, 60_000)
    s, ms = divmod(rem, 1000)
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"


def split_chunks(text: str, max_chars: int) -> list[str]:
    """Split text into chunks of at most max_chars, breaking at word boundaries."""
    chunks: list[str] = []
    current = ""
    for word in text.split():
        candidate = f"{current} {word}".strip()
        if current and len(candidate) > max_chars:
            chunks.append(current)
            current = word
        else:
            current = candidate
    if current:
        chunks.append(current)
    return chunks


def part_entries(timeline: Timeline, max_chars: Optional[int] = None) -> list[tuple[float, float, str]]:
    """Return (start, end, text) per part; long parts are split into chunks timed by character count."""
    parts: dict[int, list] = {}
    for seg in timeline.segments:
        entry = parts.setdefault(seg.part_index, [seg.start, seg.end, seg.text])
        entry[1] = max(entry[1], seg.end)
    entries: list[tuple[float, float, str]] = []
    for start, end, text in parts.values():
        if not text:
            continue
        chunks = split_chunks(text, max_chars) if max_chars else [text]
        total_chars = sum(len(c) for c in chunks) or 1
        t = start
        for i, chunk in enumerate(chunks):
            chunk_end = end if i == len(chunks) - 1 else t + (end - start) * len(chunk) / total_chars
            entries.append((t, chunk_end, chunk))
            t = chunk_end
    return entries


def export_srt(timeline: Timeline, path: str | Path, max_chars: Optional[int] = None) -> Path:
    """Write an SRT file with one cue per part (or per chunk when max_chars is set).

    Args:
        timeline: Timeline to export.
        path: Output .srt path.
        max_chars: Split long parts into cues of at most this many characters.
    """
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    lines: list[str] = []
    for n, (start, end, text) in enumerate(part_entries(timeline, max_chars), start=1):
        lines += [str(n), f"{srt_time(start)} --> {srt_time(end)}", text, ""]
    path.write_text("\n".join(lines), encoding="utf-8")
    return path
