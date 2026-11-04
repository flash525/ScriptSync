"""Align script parts to transcript word timestamps.

Algorithm (sequential, never searches backward):

1. Flatten the transcript into normalized tokens, each carrying its word's start/end time.
2. For each part, in order, slide a window of 75%-125% of the part's length over a region that
   starts where the previous part ended, scoring with rapidfuzz. A small distance penalty prefers
   the nearest good match, so a repeated phrase later in the audio does not win.
3. Refine the boundaries with anchors: match the first and last ``anchor_words`` words of the part
   separately around the coarse window, then validate the span between them.
4. Confidence = weighted start-anchor, end-anchor and span scores, reduced when the span length is
   inconsistent with the part length.
5. Parts that cannot be found get boundaries interpolated from their neighbours (by word count).
6. Start times are forced to be strictly increasing; each part ends where the next one starts and
   the last part ends at the audio duration.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional, Sequence

from rapidfuzz import fuzz

from .models import Part, PartMatch, Word
from .text import tokenize

log = logging.getLogger(__name__)

NOT_FOUND_CONFIDENCE = 0.50   # below this a match is discarded and interpolated
DISTANCE_PENALTY = 0.15       # score points lost per token between cursor and match start
MAX_DISTANCE_PENALTY = 15.0


@dataclass
class AlignOptions:
    """Tunable alignment parameters."""

    anchor_words: int = 8
    first_part_at_zero: bool = True
    min_segment_seconds: float = 0.2
    window_tolerance: float = 0.25


@dataclass
class _Tokens:
    text: list[str] = field(default_factory=list)
    start: list[float] = field(default_factory=list)
    end: list[float] = field(default_factory=list)

    def __len__(self) -> int:
        return len(self.text)


@dataclass
class _Found:
    start_tok: int
    end_tok: int        # exclusive
    confidence: float
    note: str = ""
    coarse_score: float = 0.0


def flatten_words(words: Sequence[Word]) -> _Tokens:
    """Turn transcript words into normalized tokens with times (one word may yield several tokens)."""
    toks = _Tokens()
    for w in words:
        for t in tokenize(w.text):
            toks.text.append(t)
            toks.start.append(w.start)
            toks.end.append(w.end)
    return toks


def _ratio(a: Sequence[str], b: Sequence[str]) -> float:
    """Character-level similarity (0-100) of two token sequences; tolerant to misspellings."""
    if not a or not b:
        return 0.0
    return fuzz.ratio(" ".join(a), " ".join(b))


def _window_sizes(n: int, tolerance: float) -> list[int]:
    lo, hi = max(1, round(n * (1 - tolerance))), max(1, round(n * (1 + tolerance)))
    step = max(1, (hi - lo) // 4)
    sizes = sorted(set(list(range(lo, hi + 1, step)) + [n, hi]))
    return sizes


def _coarse_search(toks: _Tokens, part: list[str], lo: int, hi: int, tolerance: float) -> tuple[int, int, float]:
    """Best (start, size, penalized score) of a sliding window in toks[lo:hi]."""
    n = len(part)
    total = len(toks)
    hi = min(hi, total)
    if lo >= total:
        return lo, 0, 0.0
    part_str = " ".join(part)
    sizes = _window_sizes(n, tolerance)
    step = max(1, n // 25)

    def scan(positions: range) -> tuple[int, int, float]:
        best = (lo, sizes[0], -1.0)
        for j in positions:
            penalty = min(MAX_DISTANCE_PENALTY, DISTANCE_PENALTY * (j - lo))
            for m in sizes:
                if j + m > total and m > sizes[0]:
                    break
                window = toks.text[j:j + m]
                score = fuzz.ratio(" ".join(window), part_str, score_cutoff=max(0.0, best[2] + penalty)) - penalty
                if score > best[2]:
                    best = (j, m, score)
        return best

    best = scan(range(lo, max(lo + 1, hi), step))
    if step > 1:
        j0 = best[0]
        best = max(best, scan(range(max(lo, j0 - step), min(max(lo + 1, hi), j0 + step + 1))), key=lambda b: b[2])
    return best


def _anchor_start(toks: _Tokens, head: list[str], lo: int, center: int, radius: int) -> tuple[int, float]:
    """Best start index for the first words of a part near `center`."""
    k = len(head)
    best_j, best_s = center, -1.0
    for j in range(max(lo, center - radius), min(len(toks), center + radius + 1)):
        for s in (k - 1, k, k + 1):
            if s < 1:
                continue
            score = _ratio(toks.text[j:j + s], head) - 0.01 * abs(j - center)
            if score > best_s:
                best_j, best_s = j, score
    return best_j, max(0.0, best_s)


def _anchor_end(toks: _Tokens, tail: list[str], min_end: int, center: int, radius: int) -> tuple[int, float]:
    """Best exclusive end index for the last words of a part near `center`."""
    k = len(tail)
    best_e, best_s = center, -1.0
    for e in range(max(min_end, center - radius), min(len(toks), center + radius) + 1):
        for s in (k - 1, k, k + 1):
            if s < 1 or e - s < 0:
                continue
            score = _ratio(toks.text[e - s:e], tail) - 0.01 * abs(e - center)
            if score > best_s:
                best_e, best_s = e, score
    return best_e, max(0.0, best_s)


def _length_factor(span: int, n: int) -> float:
    """1.0 when the matched span length is plausible for the part, lower otherwise."""
    if n == 0:
        return 0.0
    r = span / n
    if 0.75 <= r <= 1.33:
        return 1.0
    if r < 0.75:
        return max(0.0, r / 0.75)
    return max(0.0, 1.33 / r)


def _find_part(toks: _Tokens, part: list[str], cursor: int, floor: int, is_first: bool,
               opts: AlignOptions) -> Optional[_Found]:
    """Locate one part in the transcript starting at `cursor`.

    `floor` is the first token after the previous part's start; the start anchor may reach a few
    tokens back before `cursor` (but not below `floor`) in case the previous end anchor overshot.
    """
    n = len(part)
    if n == 0 or cursor >= len(toks):
        return None
    span = 2 * n + 60 + (n + 200 if is_first else 0)
    j, m, score = _coarse_search(toks, part, cursor, cursor + span, opts.window_tolerance)
    if score < 60 and cursor + span < len(toks):
        j2, m2, score2 = _coarse_search(toks, part, cursor, cursor + 6 * n + 400, opts.window_tolerance)
        if score2 > score:
            j, m, score = j2, m2, score2
    if m == 0:
        return None

    k = max(1, min(opts.anchor_words, n))
    radius = k + 3
    lowest = max(floor, cursor - 3)
    start, start_s = _anchor_start(toks, part[:k], lowest, j, radius)
    # A stutter ("Rivers Rivers carry...") belongs to this part: move the start to the first repeat.
    while start - 1 >= lowest and fuzz.ratio(toks.text[start - 1], toks.text[start]) >= 80:
        start -= 1
    end, end_s = _anchor_end(toks, part[-k:], start + 1, j + m, radius)
    if end <= start:
        start, end = j, j + m
    span_s = _ratio(toks.text[start:end], part)
    confidence = (0.25 * start_s + 0.25 * end_s + 0.5 * span_s) / 100 * _length_factor(end - start, n)
    note = ""
    if _length_factor(end - start, n) < 1.0:
        note = f"matched span has {end - start} words, script part has {n}"
    return _Found(start, end, round(max(0.0, min(1.0, confidence)), 3), note, coarse_score=score)


def _next_part_fits_better(toks: _Tokens, found: _Found, next_part: list[str], cursor: int, opts: AlignOptions) -> bool:
    """True when the next part matches at (or before) the spot found for this part, and matches better.

    That means the narrator skipped this part and its 'match' is really the next part's speech.
    """
    if not next_part:
        return False
    span = 2 * len(next_part) + 60
    j, m, score = _coarse_search(toks, next_part, cursor, cursor + span, opts.window_tolerance)
    return m > 0 and j <= found.start_tok + 2 and score > found.coarse_score + 5


def align_parts(
    parts: Sequence[Part],
    words: Sequence[Word],
    duration: float,
    options: Optional[AlignOptions] = None,
) -> list[PartMatch]:
    """Find the start and end time of every script part.

    Args:
        parts: Script parts in order.
        words: Transcript words in time order.
        duration: Audio duration in seconds (end of the last part).
        options: Alignment options.

    Returns:
        One PartMatch per part, strictly ordered, contiguous and covering [0 or first word, duration].
    """
    opts = options or AlignOptions()
    toks = flatten_words(words)
    part_tokens = [tokenize(p.text) for p in parts]
    found: list[Optional[_Found]] = []
    cursor = floor = 0
    for i, ptoks in enumerate(part_tokens):
        result = _find_part(toks, ptoks, cursor, floor, i == 0, opts)
        if result is not None and result.confidence < NOT_FOUND_CONFIDENCE:
            log.debug("Part %d best match too weak (%.2f); will interpolate", parts[i].index, result.confidence)
            result = None
        if result is not None and i + 1 < len(parts) and result.confidence < 0.9 and \
                _next_part_fits_better(toks, result, part_tokens[i + 1], cursor, opts):
            log.debug("Part %d looks skipped: part %d matches its spot better", parts[i].index, parts[i + 1].index)
            result = None
        found.append(result)
        if result is not None:
            prev = next((f for f in reversed(found[:-1]) if f is not None), None)
            if prev is not None and result.start_tok < prev.end_tok:
                prev.end_tok = result.start_tok  # start anchor wins over an overshooting end anchor
            cursor, floor = result.end_tok, result.start_tok + 1

    starts = _resolve_starts(parts, part_tokens, found, toks, duration, opts)
    matches: list[PartMatch] = []
    for i, part in enumerate(parts):
        f = found[i]
        end = starts[i + 1] if i + 1 < len(parts) else duration
        matches.append(PartMatch(
            part_index=part.index,
            start=round(starts[i], 3),
            end=round(end, 3),
            confidence=f.confidence if f else 0.0,
            matched=f is not None,
            start_word=f.start_tok if f else None,
            end_word=f.end_tok - 1 if f else None,
            note=(f.note if f else "not found in transcript; boundaries interpolated"),
        ))
    _log_summary(matches)
    return matches


def _resolve_starts(parts: Sequence[Part], part_tokens: list[list[str]], found: list[Optional[_Found]],
                    toks: _Tokens, duration: float, opts: AlignOptions) -> list[float]:
    """Compute start times: matched parts from tokens, unmatched interpolated, then made strictly increasing."""
    n = len(parts)
    starts: list[Optional[float]] = [toks.start[f.start_tok] if f else None for f in found]

    i = 0
    while i < n:
        if starts[i] is not None:
            i += 1
            continue
        j = i
        while j < n and starts[j] is None:
            j += 1
        prev = found[i - 1] if i > 0 else None
        left = toks.end[prev.end_tok - 1] if prev else (toks.start[0] if (len(toks) and not opts.first_part_at_zero) else 0.0)
        right = starts[j] if j < n else duration
        if right is None or right < left:
            right = left
        weights = [len(part_tokens[k]) + 1 for k in range(i, j)]
        total = float(sum(weights))
        acc = 0.0
        for k in range(i, j):
            starts[k] = left + (right - left) * acc / total
            acc += weights[k - i]
        i = j

    result = [float(s) for s in starts]  # type: ignore[arg-type]
    if n and opts.first_part_at_zero:
        result[0] = 0.0
    min_seg = opts.min_segment_seconds
    if n * min_seg > duration > 0:
        min_seg = duration / (n + 1)
    for k in range(1, n):
        if result[k] < result[k - 1] + min_seg:
            result[k] = result[k - 1] + min_seg
    for k in range(n - 1, -1, -1):  # keep everything inside the audio
        limit = duration - min_seg * (n - k)
        if result[k] > limit:
            result[k] = max(0.0, limit)
    return result


def _log_summary(matches: list[PartMatch]) -> None:
    found = sum(m.matched for m in matches)
    log.info("Aligned %d/%d parts in the transcript", found, len(matches))
    for m in matches:
        if not m.matched:
            log.warning("Part %d: %s", m.part_index, m.note)


def refine_with_whisperx(audio_path: str | Path, parts: Sequence[Part], matches: list[PartMatch],
                         words: Sequence[Word], language: Optional[str], device: str = "cpu") -> list[PartMatch]:
    """Optionally refine each part's start time with WhisperX forced alignment of the script text.

    Each part's script text is force-aligned to the audio around its fuzzy match; the first aligned
    word's start becomes the part start. Requires `pip install whisperx`. Returns the input unchanged
    if WhisperX is unavailable or fails.
    """
    try:
        import whisperx
    except ImportError:
        log.warning("use_whisperx is enabled but whisperx is not installed (pip install whisperx); skipping")
        return matches
    try:
        audio = whisperx.load_audio(str(audio_path))
        model_a, metadata = whisperx.load_align_model(language_code=language or "en", device=device)
    except Exception as exc:
        log.warning("WhisperX could not load (%s); keeping fuzzy alignment", exc)
        return matches

    refined = [m.model_copy() for m in matches]
    for i, (part, m) in enumerate(zip(parts, refined)):
        if not m.matched or m.end_word is None:
            continue
        seg_end = words[min(m.end_word, len(words) - 1)].end + 0.5 if words else m.end
        segment = {"text": part.text, "start": max(0.0, m.start - 1.0), "end": seg_end}
        try:
            result = whisperx.align([segment], model_a, metadata, audio, device, return_char_alignments=False)
        except Exception as exc:
            log.debug("WhisperX failed for part %d: %s", part.index, exc)
            continue
        first = next((w for w in result.get("word_segments", []) if "start" in w), None)
        if first is None:
            continue
        lower = refined[i - 1].start + 0.05 if i > 0 else 0.0
        if lower <= first["start"] < m.end:
            m.start = round(float(first["start"]), 3)
            if i > 0:
                refined[i - 1].end = m.start
    if refined and matches[0].start == 0.0:
        refined[0].start = 0.0
    return refined
