"""Build, validate and convert the Timeline."""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Optional, Sequence

from .config import Config, MissingImagePolicy
from .images import ImageReport
from .models import Part, PartMatch, Segment, Timeline

log = logging.getLogger(__name__)

US_PER_SECOND = 1_000_000
GAP_TOLERANCE = 0.001  # seconds


class TimelineError(Exception):
    """Raised when a timeline is invalid or cannot be built."""


def seconds_to_us(seconds: float) -> int:
    """Convert seconds to integer microseconds (round half away from zero, no float drift)."""
    return int(round(seconds * US_PER_SECOND))


def segment_bounds_us(starts: Sequence[float], total: float) -> list[tuple[int, int]]:
    """Return (start_us, duration_us) per segment so that segments are exactly contiguous.

    Each boundary is converted once and shared by the two neighbouring segments, so rounding can
    never create a gap or an overlap: start[i] + duration[i] == start[i + 1].
    """
    bounds = [seconds_to_us(s) for s in starts] + [seconds_to_us(total)]
    return [(bounds[i], bounds[i + 1] - bounds[i]) for i in range(len(starts))]


def build_timeline(
    parts: Sequence[Part],
    matches: Sequence[PartMatch],
    images: ImageReport,
    audio_path: str | Path,
    duration: float,
    config: Config,
    script_path: Optional[str | Path] = None,
    images_dir: Optional[str | Path] = None,
) -> Timeline:
    """Combine alignment results and image mapping into a Timeline.

    Parts with several images (3_a, 3_b) are split evenly. Parts without an image follow
    ``config.missing_image``: reuse the previous image, show a black frame, or raise.
    """
    if len(parts) != len(matches):
        raise TimelineError("Internal error: parts and matches differ in length")
    if images.missing and config.missing_image is MissingImagePolicy.error:
        raise TimelineError(
            f"No image for part(s) {images.missing}. Add the images or use --missing-image previous|black."
        )
    segments: list[Segment] = []
    previous_image: Optional[str] = None
    for part, match in zip(parts, matches):
        paths = [str(Path(p).resolve()) for p in images.by_part.get(part.index, [])]
        note = match.note
        if not paths:
            if config.missing_image is MissingImagePolicy.previous and previous_image:
                paths = [previous_image]
                note = (note + "; " if note else "") + "no image: reusing previous"
            else:
                paths = [None]  # type: ignore[list-item]
                note = (note + "; " if note else "") + "no image: black frame"
        needs_review = match.confidence < config.confidence_threshold
        length = (match.end - match.start) / len(paths)
        for k, path in enumerate(paths):
            start = match.start + k * length
            end = match.end if k == len(paths) - 1 else match.start + (k + 1) * length
            segments.append(Segment(
                part_index=part.index, start=round(start, 3), end=round(end, 3), image_path=path,
                confidence=match.confidence, text=part.text, needs_review=needs_review, sub_index=k, note=note,
            ))
        if paths[-1]:
            previous_image = paths[-1]
    timeline = Timeline(
        audio_path=str(Path(audio_path).resolve()),
        duration=round(duration, 3),
        segments=segments,
        settings=config.project_settings(),
        script_path=str(Path(script_path).resolve()) if script_path else None,
        images_dir=str(Path(images_dir).resolve()) if images_dir else None,
    )
    problems = validate_timeline(timeline)
    if problems:
        raise TimelineError("Built an invalid timeline: " + "; ".join(problems))
    return timeline


def validate_timeline(timeline: Timeline) -> list[str]:
    """Return a list of problems: unordered, overlapping, gapped, empty or out-of-range segments."""
    problems: list[str] = []
    segs = timeline.segments
    if not segs:
        return ["timeline has no segments"]
    if segs[0].start < -GAP_TOLERANCE:
        problems.append(f"first segment starts before 0 ({segs[0].start})")
    for i, seg in enumerate(segs):
        label = f"segment {i + 1} (part {seg.part_index})"
        if seg.end - seg.start <= 0:
            problems.append(f"{label} has non-positive duration ({seg.start} -> {seg.end})")
        if seg.image_path and not Path(seg.image_path).is_file():
            problems.append(f"{label} image not found: {seg.image_path}")
        if i + 1 < len(segs):
            nxt = segs[i + 1]
            if nxt.start < seg.start:
                problems.append(f"{label} is out of order")
            gap = nxt.start - seg.end
            if gap > GAP_TOLERANCE:
                problems.append(f"gap of {gap:.3f}s after {label}")
            elif gap < -GAP_TOLERANCE:
                problems.append(f"overlap of {-gap:.3f}s after {label}")
    if abs(segs[-1].end - timeline.duration) > GAP_TOLERANCE:
        problems.append(f"last segment ends at {segs[-1].end}, audio ends at {timeline.duration}")
    return problems


def make_contiguous(timeline: Timeline) -> Timeline:
    """Repair small hand edits: sort by start, then set every end to the next start and the last to the duration."""
    segs = sorted(timeline.segments, key=lambda s: (s.start, s.part_index, s.sub_index))
    for a, b in zip(segs, segs[1:]):
        a.end = b.start
    if segs:
        segs[-1].end = timeline.duration
    timeline.segments = segs
    return timeline


def move_boundary(timeline: Timeline, index: int, seconds: float, min_gap: float = 0.2) -> bool:
    """Move the start of segment `index` (and the end of segment `index - 1`) to `seconds`.

    The new time is clamped so both neighbouring segments keep at least `min_gap` seconds.
    The moved segment is marked as reviewed. Returns False if nothing could be moved.
    """
    segs = timeline.segments
    if not 1 <= index < len(segs):
        return False
    low = segs[index - 1].start + min_gap
    high = segs[index].end - min_gap
    if low > high:
        return False
    t = round(min(max(seconds, low), high), 3)
    if abs(t - segs[index].start) < 1e-6:
        return False
    segs[index].start = segs[index - 1].end = t
    seg = segs[index]
    seg.needs_review = False
    if "edited in review" not in seg.note:
        seg.note = (seg.note + "; " if seg.note else "") + "edited in review"
    return True


def load_timeline(path: str | Path, repair: bool = True) -> Timeline:
    """Load timeline.json; optionally repair gaps/overlaps from hand edits, then validate.

    Raises:
        TimelineError: If the timeline is still invalid.
    """
    path = Path(path)
    if not path.is_file():
        raise TimelineError(f"Timeline file not found: {path}")
    try:
        timeline = Timeline.load(path)
    except Exception as exc:
        raise TimelineError(f"Could not read {path.name}: {exc}") from exc
    if repair:
        problems = validate_timeline(timeline)
        if problems:
            log.info("Repairing timeline: %s", "; ".join(problems[:3]))
            make_contiguous(timeline)
    problems = validate_timeline(timeline)
    if problems:
        raise TimelineError(f"{path.name} is invalid: " + "; ".join(problems))
    return timeline


def summarize(timeline: Timeline) -> dict:
    """Counts for the end-of-run summary."""
    parts = {}
    for seg in timeline.segments:
        parts.setdefault(seg.part_index, seg)
    return {
        "parts": len(parts),
        "matched": sum(1 for s in parts.values() if s.confidence > 0),
        "flagged": sum(1 for s in parts.values() if s.needs_review),
        "segments": len(timeline.segments),
        "black_frames": sum(1 for s in timeline.segments if not s.image_path),
        "duration": timeline.duration,
    }


def format_time(seconds: float) -> str:
    """Format seconds as H:MM:SS.mmm (or M:SS.mmm)."""
    ms = int(round(seconds * 1000))
    h, rem = divmod(ms, 3_600_000)
    m, rem = divmod(rem, 60_000)
    s, ms = divmod(rem, 1000)
    return f"{h}:{m:02d}:{s:02d}.{ms:03d}" if h else f"{m}:{s:02d}.{ms:03d}"
