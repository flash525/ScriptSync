"""Render the timeline to an MP4 with FFmpeg (H.264 + AAC)."""

from __future__ import annotations

import logging
import subprocess
from pathlib import Path
from typing import Callable, Optional

from tqdm import tqdm

from ..config import Config
from ..images import render_frame
from ..media import MediaError, find_ffmpeg
from ..models import Timeline

log = logging.getLogger(__name__)


def frame_boundaries(starts: list[float], duration: float, fps: int) -> list[int]:
    """Quantize segment boundaries to frame numbers; every segment gets at least one frame."""
    frames = [round(s * fps) for s in starts] + [max(1, round(duration * fps))]
    for i in range(1, len(frames)):
        frames[i] = max(frames[i], frames[i - 1] + 1)
    return frames


def _concat_path(path: Path) -> str:
    return "file '" + path.resolve().as_posix().replace("'", "'\\''") + "'"


def write_concat_list(timeline: Timeline, frames_dir: Path, list_path: Path) -> None:
    """Write an FFmpeg concat-demuxer list with frame-exact durations."""
    st = timeline.settings
    starts = [s.start for s in timeline.segments]
    bounds = frame_boundaries(starts, timeline.duration, st.fps)
    lines: list[str] = []
    last: Optional[Path] = None
    for i, seg in enumerate(timeline.segments):
        frame = render_frame(seg.image_path, frames_dir, st.width, st.height, st.fit_mode)
        lines.append(_concat_path(frame))
        lines.append(f"duration {(bounds[i + 1] - bounds[i]) / st.fps:.6f}")
        last = frame
    if last is not None:
        lines.append(_concat_path(last))  # concat demuxer quirk: repeat the last file so its duration applies
    list_path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def render_mp4(timeline: Timeline, out_path: str | Path, config: Optional[Config] = None,
               progress: Optional[Callable[[float], None]] = None) -> Path:
    """Render the timeline to an MP4.

    Each image is fitted to the target resolution with Pillow, then concatenated with
    frame-exact durations and muxed with the voice-over.

    Raises:
        MediaError: If FFmpeg fails.
    """
    config = config or Config()
    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    work = out_path.parent / "_render"
    work.mkdir(exist_ok=True)
    list_path = work / "images.txt"
    log.info("Preparing %d frames at %dx%d", len(timeline.segments), timeline.settings.width, timeline.settings.height)
    write_concat_list(timeline, work / "frames", list_path)

    fps = timeline.settings.fps
    cmd = [
        find_ffmpeg(), "-y", "-hide_banner", "-nostats",
        "-f", "concat", "-safe", "0", "-i", str(list_path),
        "-i", str(timeline.audio_path),
        "-map", "0:v:0", "-map", "1:a:0",
        "-vf", f"fps={fps},format=yuv420p",
        "-c:v", "libx264", "-preset", config.video_preset, "-tune", "stillimage", "-crf", str(config.video_crf),
        "-r", str(fps),
        "-c:a", "aac", "-b:a", config.audio_bitrate,
        "-t", f"{timeline.duration:.3f}",
        "-movflags", "+faststart",
        "-progress", "pipe:1",
        str(out_path),
    ]
    log.info("Rendering %s", out_path.name)
    log_path = work / "ffmpeg.log"
    with open(log_path, "w", encoding="utf-8", errors="replace") as err, \
            tqdm(total=max(1, int(timeline.duration)), unit="s", desc="Rendering MP4") as bar:
        proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=err, text=True, encoding="utf-8", errors="replace")
        assert proc.stdout is not None
        for line in proc.stdout:
            if line.startswith("out_time_us=") or line.startswith("out_time_ms="):
                try:
                    seconds = int(line.split("=", 1)[1]) / 1_000_000
                except ValueError:
                    continue
                bar.update(max(0, min(bar.total, int(seconds)) - bar.n))
                if progress and timeline.duration:
                    progress(min(1.0, seconds / timeline.duration))
        code = proc.wait()
        bar.update(bar.total - bar.n)
    if code != 0:
        tail = "\n".join(log_path.read_text(encoding="utf-8", errors="replace").splitlines()[-15:])
        raise MediaError(f"FFmpeg failed (exit {code}). Last lines of {log_path}:\n{tail}")
    log.info("MP4 written: %s", out_path)
    return out_path
