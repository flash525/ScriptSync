"""End-to-end: samples/ (30 s voice-over, 5-part script, 5 images) -> timeline.json -> MP4.

Uses the small 'base.en' Whisper model (downloaded once, ~140 MB). Skip with: pytest -m "not integration"
"""

import shutil
from pathlib import Path

import av
import pytest

from scriptsync.config import Config
from scriptsync.media import audio_duration
from scriptsync.pipeline import Target, align_project, export_timeline
from scriptsync.timeline import load_timeline, validate_timeline

SAMPLES = Path(__file__).resolve().parents[1] / "samples"
pytestmark = pytest.mark.integration

# The images are solid colours: 1 blue, 2 orange, 3 green, 4 red, 5 purple
COLORS = {1: (31, 119, 180), 2: (255, 127, 14), 3: (44, 160, 44), 4: (214, 39, 40), 5: (148, 103, 189)}


@pytest.fixture(scope="module")
def result(tmp_path_factory):
    if not (SAMPLES / "voice.wav").is_file():
        pytest.skip("samples/voice.wav missing; run python samples/make_samples.py")
    out = tmp_path_factory.mktemp("out")
    audio = out / "voice.wav"  # copy, so the transcript cache is written to the temp folder, not samples/
    shutil.copy2(SAMPLES / "voice.wav", audio)
    config = Config(model="base.en", language="en", width=640, height=360, video_preset="ultrafast")
    timeline = align_project(audio, SAMPLES / "script.docx", SAMPLES / "images", out, config)
    return out, config, timeline


def test_sample_timeline(result):
    out, _, timeline = result
    assert [s.part_index for s in timeline.segments] == [1, 2, 3, 4, 5]
    assert validate_timeline(timeline) == []
    assert all(s.confidence >= 0.9 and not s.needs_review for s in timeline.segments)
    assert timeline.segments[0].start == 0.0
    assert timeline.segments[-1].end == pytest.approx(audio_duration(SAMPLES / "voice.wav"), abs=0.01)
    # Part boundaries fall on the first word of each part (sample TTS speaks ~7 s per part)
    starts = [s.start for s in timeline.segments]
    assert all(5.0 < b - a < 9.0 for a, b in zip(starts, starts[1:]))
    assert load_timeline(out / "timeline.json").model_dump() == timeline.model_dump()
    assert (out / "parts.srt").read_text(encoding="utf-8").count("-->") == 5


def test_sample_mp4(result):
    out, config, timeline = result
    exported = export_timeline(timeline, Target.mp4, out, config)
    mp4 = exported.outputs["mp4"]
    assert audio_duration(mp4) == pytest.approx(timeline.duration, abs=0.1)
    with av.open(str(mp4)) as container:
        stream = container.streams.video[0]
        assert (stream.width, stream.height) == (640, 360)
        frames = [(f.time, f.to_image().getpixel((320, 300))) for f in container.decode(stream)]

    def color_at(t):
        return min(frames, key=lambda f: abs(f[0] - t))[1]

    for seg in timeline.segments:
        mid = (seg.start + seg.end) / 2
        got, want = color_at(mid), COLORS[seg.part_index]
        assert sum(abs(g - w) for g, w in zip(got, want)) < 40, (seg.part_index, got, want)
