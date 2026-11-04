import subprocess
from pathlib import Path

import av
import pytest
from PIL import Image

from scriptsync.config import Config
from scriptsync.exporters.ffmpeg_render import frame_boundaries, render_mp4
from scriptsync.exporters.srt import export_srt, split_chunks, srt_time
from scriptsync.media import audio_duration, find_ffmpeg
from scriptsync.models import ProjectSettings, Segment, Timeline

COLORS = [(255, 0, 0), (0, 255, 0), (0, 0, 255)]


def make_timeline(tmp: Path, starts=(0.0, 1.0, 2.2), duration=3.0) -> Timeline:
    audio = tmp / "tone.wav"
    subprocess.run([find_ffmpeg(), "-y", "-f", "lavfi", "-i", f"sine=frequency=440:duration={duration}",
                    str(audio)], check=True, capture_output=True)
    segs = []
    for i, (start, color) in enumerate(zip(starts, COLORS)):
        img = tmp / f"{i + 1}.png"
        Image.new("RGB", (64, 64), color).save(img)
        end = starts[i + 1] if i + 1 < len(starts) else duration
        segs.append(Segment(part_index=i + 1, start=start, end=end, image_path=str(img),
                            text=f"Part {i + 1} words go here and here"))
    return Timeline(audio_path=str(audio), duration=duration, segments=segs,
                    settings=ProjectSettings(width=160, height=90, fps=10))


def test_srt_time_and_chunks():
    assert srt_time(3725.2504) == "01:02:05,250"
    assert split_chunks("one two three four five", 9) == ["one two", "three", "four five"]


def test_export_srt(tmp_path: Path):
    tl = make_timeline(tmp_path)
    text = export_srt(tl, tmp_path / "parts.srt").read_text(encoding="utf-8")
    assert "1\n00:00:00,000 --> 00:00:01,000\nPart 1 words go here and here\n" in text
    assert "00:00:02,200 --> 00:00:03,000" in text
    chunked = export_srt(tl, tmp_path / "subs.srt", max_chars=12).read_text(encoding="utf-8")
    assert chunked.count("-->") > 3


def test_frame_boundaries():
    assert frame_boundaries([0.0, 1.0, 2.2], 3.0, 10) == [0, 10, 22, 30]
    assert frame_boundaries([0.0, 0.01, 0.02], 0.03, 30) == [0, 1, 2, 3]  # never zero-length


def test_render_mp4_timing(tmp_path: Path):
    tl = make_timeline(tmp_path)
    out = render_mp4(tl, tmp_path / "out" / "video.mp4", Config(video_preset="ultrafast"))
    assert audio_duration(out) == pytest.approx(3.0, abs=0.1)
    with av.open(str(out)) as container:
        stream = container.streams.video[0]
        assert (stream.width, stream.height) == (160, 90)
        frames = [(f.time, f.to_image().getpixel((80, 45))) for f in container.decode(stream)]
    assert len(frames) == 30

    def color_at(t: float):
        return min(frames, key=lambda f: abs(f[0] - t))[1]

    # check the frames right at and right before each boundary
    for t, expected in [(0.0, 0), (0.9, 0), (1.0, 1), (2.1, 1), (2.2, 2), (2.9, 2)]:
        rgb = color_at(t)
        assert max(range(3), key=lambda c: rgb[c]) == expected, (t, rgb)
