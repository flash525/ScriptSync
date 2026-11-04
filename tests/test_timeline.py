from pathlib import Path

import pytest
from PIL import Image

from scriptsync.config import Config
from scriptsync.images import map_images_to_parts, scan_images
from scriptsync.models import Part, PartMatch
from scriptsync.timeline import (
    TimelineError, build_timeline, format_time, load_timeline, seconds_to_us, segment_bounds_us, validate_timeline,
)


@pytest.fixture
def setup(tmp_path: Path):
    folder = tmp_path / "images"
    folder.mkdir()
    for name in ["1.jpg", "3_a.png", "3_b.png", "4.jpg"]:
        Image.new("RGB", (16, 9)).save(folder / name)
    parts = [Part(index=i, text=f"part {i} text") for i in range(1, 5)]
    matches = [
        PartMatch(part_index=1, start=0.0, end=3.0, confidence=0.95),
        PartMatch(part_index=2, start=3.0, end=7.5, confidence=0.5),
        PartMatch(part_index=3, start=7.5, end=12.0, confidence=0.9),
        PartMatch(part_index=4, start=12.0, end=20.0, confidence=0.8),
    ]
    images, unnumbered = scan_images(folder)
    report = map_images_to_parts(images, [1, 2, 3, 4], unnumbered)
    return parts, matches, report, tmp_path


def test_build_timeline_policies(setup):
    parts, matches, report, tmp = setup
    tl = build_timeline(parts, matches, report, tmp / "voice.wav", 20.0, Config())
    assert [s.part_index for s in tl.segments] == [1, 2, 3, 3, 4]
    assert tl.segments[1].image_path == tl.segments[0].image_path  # previous image reused for part 2
    assert tl.segments[1].needs_review and not tl.segments[0].needs_review
    assert (tl.segments[2].start, tl.segments[2].end, tl.segments[3].end) == (7.5, 9.75, 12.0)  # 3_a / 3_b split evenly
    assert validate_timeline(tl) == []

    black = build_timeline(parts, matches, report, tmp / "voice.wav", 20.0, Config(missing_image="black"))
    assert black.segments[1].image_path is None
    with pytest.raises(TimelineError, match="No image for part"):
        build_timeline(parts, matches, report, tmp / "voice.wav", 20.0, Config(missing_image="error"))


def test_save_load_roundtrip_and_repair(setup):
    parts, matches, report, tmp = setup
    tl = build_timeline(parts, matches, report, tmp / "voice.wav", 20.0, Config())
    path = tl.save(tmp / "out" / "timeline.json")
    assert load_timeline(path).model_dump() == tl.model_dump()

    # A hand edit moves part 4 earlier but forgets to update part 3's end -> overlap gets repaired
    tl.segments[4].start = 11.0
    tl.save(path)
    repaired = load_timeline(path)
    assert repaired.segments[3].end == 11.0
    assert validate_timeline(repaired) == []


def test_validate_detects_problems(setup):
    parts, matches, report, tmp = setup
    tl = build_timeline(parts, matches, report, tmp / "voice.wav", 20.0, Config())
    tl.segments[1].end = 6.0                   # gap
    tl.segments[3].start = tl.segments[3].end  # zero length
    tl.segments[-1].end = 19.0                 # does not reach the end
    problems = " | ".join(validate_timeline(tl))
    assert "gap" in problems and "non-positive" in problems and "audio ends" in problems


def test_microsecond_conversion_has_no_gaps():
    assert seconds_to_us(1.0) == 1_000_000
    assert seconds_to_us(0.1 + 0.2) == 300_000          # float noise is rounded away
    assert seconds_to_us(1259.633333) == 1_259_633_333
    starts = [0.0, 0.1, 0.3333333, 0.6666667, 1.0000004, 7.123456789]
    bounds = segment_bounds_us(starts, 9.87654321)
    for (s1, d1), (s2, _) in zip(bounds, bounds[1:]):
        assert s1 + d1 == s2
    assert bounds[-1][0] + bounds[-1][1] == seconds_to_us(9.87654321)
    assert all(d > 0 for _, d in bounds)


def test_move_boundary(setup):
    from scriptsync.timeline import move_boundary

    parts, matches, report, tmp = setup
    tl = build_timeline(parts, matches, report, tmp / "voice.wav", 20.0, Config())
    assert move_boundary(tl, 1, 2.5)                       # part 2 now starts at 2.5
    assert (tl.segments[0].end, tl.segments[1].start) == (2.5, 2.5)
    assert not tl.segments[1].needs_review and "edited" in tl.segments[1].note
    assert move_boundary(tl, 1, -5.0)                      # clamped: part 1 keeps 0.2 s
    assert tl.segments[1].start == 0.2
    assert move_boundary(tl, 1, 99.0)                      # clamped below part 2's end
    assert tl.segments[1].start == pytest.approx(tl.segments[1].end - 0.2)
    assert not move_boundary(tl, 0, 1.0)                   # first segment always starts at its own start
    assert validate_timeline(tl) == []


def test_format_time():
    assert format_time(3.5) == "0:03.500"
    assert format_time(3725.25) == "1:02:05.250"
