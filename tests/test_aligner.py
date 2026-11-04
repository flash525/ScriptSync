"""Alignment on synthetic transcripts (each word lasts 0.4 s, 0.1 s gap)."""

from __future__ import annotations

import random

import pytest

from scriptsync.aligner import AlignOptions, align_parts
from scriptsync.models import Part, Word

PARTS_TEXT = [
    "Water is always on the move and every drop on Earth takes part in a long journey called the water cycle",
    "First the sun warms the oceans and lakes so that water turns into vapour and rises high into the sky",
    "As the vapour cools it forms tiny droplets and millions of droplets gather together to make big clouds",
    "When the clouds grow heavy the water falls back to the ground as rain or snow or sometimes as hail",
    "Rivers carry the water back to the sea and the whole cycle begins again for every single drop",
]


def make_parts(texts=PARTS_TEXT) -> list[Part]:
    return [Part(index=i + 1, text=t) for i, t in enumerate(texts)]


def speak(chunks: list[list[str]], t0: float = 0.0) -> tuple[list[Word], list[float]]:
    """Turn word chunks into timed Words; return words and the start time of each chunk."""
    words: list[Word] = []
    starts: list[float] = []
    t = t0
    for chunk in chunks:
        starts.append(t)
        for w in chunk:
            words.append(Word(text=w, start=round(t, 3), end=round(t + 0.4, 3)))
            t += 0.5
        t += 0.7  # pause between parts
    return words, starts


def total(words: list[Word]) -> float:
    return words[-1].end + 1.0


def assert_contiguous(matches, duration):
    for a, b in zip(matches, matches[1:]):
        assert a.end == pytest.approx(b.start)
        assert b.start > a.start
    assert matches[-1].end == pytest.approx(duration)


def test_exact_transcript():
    chunks = [t.split() for t in PARTS_TEXT]
    words, starts = speak(chunks)
    matches = align_parts(make_parts(), words, total(words))
    assert [m.start for m in matches] == pytest.approx([0.0] + starts[1:])
    assert all(m.confidence > 0.95 for m in matches)
    assert_contiguous(matches, total(words))


def test_first_part_at_first_word():
    chunks = [t.split() for t in PARTS_TEXT]
    words, starts = speak(chunks, t0=2.5)
    matches = align_parts(make_parts(), words, total(words), AlignOptions(first_part_at_zero=False))
    assert matches[0].start == pytest.approx(2.5)
    matches = align_parts(make_parts(), words, total(words))
    assert matches[0].start == 0.0


def test_skipped_repeated_and_misspelled_words():
    chunks = [t.split() for t in PARTS_TEXT]
    chunks[0].remove("always")                       # skipped word
    chunks[1].insert(3, "the")                       # repeated word "the the"
    chunks[2] = [w.replace("vapour", "vapor") for w in chunks[2]]   # spelling difference
    chunks[3][1] = "clowds"                          # Whisper misspelling
    chunks[4] = ["Rivers", "Rivers"] + chunks[4][1:]  # stutter at the start
    words, starts = speak(chunks)
    matches = align_parts(make_parts(), words, total(words))
    assert [m.start for m in matches[1:]] == pytest.approx(starts[1:])
    assert all(m.confidence > 0.8 for m in matches)


def test_punctuation_and_case_in_transcript():
    chunks = [t.split() for t in PARTS_TEXT]
    chunks = [[w.capitalize() + ("," if k % 5 == 4 else "") for k, w in enumerate(c)] for c in chunks]
    words, starts = speak(chunks)
    matches = align_parts(make_parts(), words, total(words))
    assert [m.start for m in matches[1:]] == pytest.approx(starts[1:])


def test_missing_part_is_interpolated_and_flagged():
    chunks = [t.split() for t in PARTS_TEXT]
    spoken = [chunks[0], chunks[1], chunks[3], chunks[4]]   # narrator skipped part 3
    words, starts = speak(spoken)
    matches = align_parts(make_parts(), words, total(words))
    assert matches[1].start == pytest.approx(starts[1])
    assert matches[3].start == pytest.approx(starts[2])
    assert matches[4].start == pytest.approx(starts[3])
    assert not matches[2].matched and matches[2].confidence == 0.0
    assert matches[1].start < matches[2].start < matches[3].start
    assert_contiguous(matches, total(words))


def test_unscripted_intro_and_ad_lib():
    chunks = [t.split() for t in PARTS_TEXT]
    intro = "hello everyone welcome back to the channel please like and subscribe".split()
    adlib = "by the way this is my favourite part".split()
    words, starts = speak([intro, chunks[0], chunks[1], adlib, chunks[2], chunks[3], chunks[4]])
    matches = align_parts(make_parts(), words, total(words), AlignOptions(first_part_at_zero=False))
    expected = [starts[1], starts[2], starts[4], starts[5], starts[6]]
    assert [m.start for m in matches] == pytest.approx(expected)


def test_repeated_phrase_later_does_not_pull_match_forward():
    texts = ["the water cycle is simple", "now look at the clouds above us", "the water cycle is simple"]
    words, starts = speak([t.split() for t in texts])
    matches = align_parts(make_parts(texts), words, total(words))
    assert [m.start for m in matches[1:]] == pytest.approx(starts[1:])


def test_noisy_long_transcript_keeps_order():
    rng = random.Random(7)
    vocab = "alpha bravo charlie delta echo foxtrot golf hotel india juliet kilo lima mike november oscar papa".split()
    texts = [" ".join(rng.choice(vocab) + str(rng.randint(0, 99)) for _ in range(rng.randint(20, 60))) for _ in range(30)]
    chunks = []
    for t in texts:
        c = t.split()
        for _ in range(2):  # random deletions
            del c[rng.randrange(len(c))]
        chunks.append(c)
    words, starts = speak(chunks)
    matches = align_parts(make_parts(texts), words, total(words))
    assert [m.start for m in matches[1:]] == pytest.approx(starts[1:])
    assert_contiguous(matches, total(words))


def test_empty_transcript_interpolates_everything():
    matches = align_parts(make_parts(), [], 50.0)
    assert not any(m.matched for m in matches)
    assert matches[0].start == 0.0
    assert_contiguous(matches, 50.0)
    lengths = [m.end - m.start for m in matches]
    assert all(l > 5 for l in lengths)
