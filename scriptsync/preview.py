"""Browser-friendly preview assets (small MP3 + fitted JPEG frames) for the scene player."""

from __future__ import annotations

import base64
import hashlib
import logging
import shutil
import subprocess
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

from .images import render_frame
from .media import MediaError, find_ffmpeg
from .models import Timeline

log = logging.getLogger(__name__)

STATIC_ROOT = Path(__file__).with_name("static")  # served by Streamlit at /app/static/
KEEP_PREVIEWS = 3


@dataclass
class PreviewAssets:
    """Files for one timeline preview."""

    folder: Path
    audio: Path
    frames: dict[Optional[str], Path] = field(default_factory=dict)  # image_path (None = black) -> frame
    width: int = 960
    height: int = 540


def _key(timeline: Timeline) -> str:
    audio = Path(timeline.audio_path)
    stat = audio.stat()
    return hashlib.sha1(f"{audio.resolve()}|{stat.st_size}|{stat.st_mtime_ns}".encode()).hexdigest()[:12]


def _prune(previews: Path, keep: Path) -> None:
    """Delete old preview folders, keeping the newest few."""
    folders = sorted((p for p in previews.iterdir() if p.is_dir()), key=lambda p: p.stat().st_mtime, reverse=True)
    for old in folders[KEEP_PREVIEWS:]:
        if old != keep:
            shutil.rmtree(old, ignore_errors=True)


def prepare_preview(timeline: Timeline, static_root: Path = STATIC_ROOT, max_side: int = 960) -> PreviewAssets:
    """Create (or reuse) a mono 96 kbps MP3 and one fitted JPEG per image for in-browser playback.

    Frames use the project's canvas aspect ratio and fit mode, so the preview looks like the export.
    """
    st_ = timeline.settings
    scale = max_side / max(st_.width, st_.height)
    width, height = max(2, round(st_.width * scale / 2) * 2), max(2, round(st_.height * scale / 2) * 2)

    previews = static_root / "preview"
    folder = previews / _key(timeline)
    folder.mkdir(parents=True, exist_ok=True)
    folder.touch()
    audio = folder / "audio.mp3"
    if not audio.exists():
        tmp = folder / "audio.tmp.mp3"
        cmd = [find_ffmpeg(), "-y", "-hide_banner", "-loglevel", "error", "-i", str(timeline.audio_path),
               "-vn", "-ac", "1", "-b:a", "96k", str(tmp)]
        proc = subprocess.run(cmd, capture_output=True, text=True)
        if proc.returncode != 0:
            raise MediaError(f"Could not prepare preview audio: {proc.stderr.strip()[-300:]}")
        tmp.replace(audio)

    assets = PreviewAssets(folder=folder, audio=audio, width=width, height=height)
    for seg in timeline.segments:
        if seg.image_path not in assets.frames:
            src = seg.image_path if seg.image_path and Path(seg.image_path).is_file() else None
            assets.frames[seg.image_path] = render_frame(src, folder / "frames", width, height, st_.fit_mode)
    _prune(previews, folder)
    return assets


def file_url(path: Path, static_serving: bool, static_root: Path = STATIC_ROOT) -> str:
    """URL for a preview file: served statically when enabled, else an inline data URI."""
    if static_serving:
        return "/app/static/" + path.resolve().relative_to(static_root.resolve()).as_posix()
    mime = "audio/mpeg" if path.suffix == ".mp3" else "image/jpeg"
    return f"data:{mime};base64," + base64.b64encode(path.read_bytes()).decode()
