"""FFmpeg discovery and audio helpers."""

from __future__ import annotations

import shutil
import subprocess
from functools import lru_cache
from pathlib import Path

AUDIO_EXTENSIONS = {".mp3", ".wav", ".m4a", ".aac", ".flac", ".ogg", ".opus", ".wma", ".mp4"}


class MediaError(Exception):
    """Raised for missing tools or unreadable media."""


@lru_cache(maxsize=1)
def find_ffmpeg() -> str:
    """Return the ffmpeg executable: PATH first, then the binary bundled with imageio-ffmpeg.

    Raises:
        MediaError: If no ffmpeg can be found.
    """
    exe = shutil.which("ffmpeg")
    if exe:
        return exe
    try:
        import imageio_ffmpeg

        return imageio_ffmpeg.get_ffmpeg_exe()
    except Exception as exc:  # package missing or binary download failed
        raise MediaError(
            "FFmpeg was not found. Install it (Windows: 'winget install Gyan.FFmpeg', macOS: 'brew install ffmpeg') "
            "or 'pip install imageio-ffmpeg', then open a new terminal."
        ) from exc


def ffmpeg_version() -> str:
    """Return the first line of `ffmpeg -version`."""
    out = subprocess.run([find_ffmpeg(), "-version"], capture_output=True, text=True, check=False)
    return out.stdout.splitlines()[0] if out.stdout else "unknown"


def check_audio_file(path: str | Path) -> Path:
    """Validate that an audio file exists and has a supported extension."""
    path = Path(path)
    if not path.is_file():
        raise MediaError(f"Audio file not found: {path}")
    if path.suffix.lower() not in AUDIO_EXTENSIONS:
        raise MediaError(f"Unsupported audio format '{path.suffix}'. Use mp3, wav or m4a.")
    return path


def audio_duration(path: str | Path) -> float:
    """Return the audio duration in seconds (exact, via PyAV; decodes when the header has no duration)."""
    import av

    path = check_audio_file(path)
    try:
        with av.open(str(path)) as container:
            stream = next((s for s in container.streams if s.type == "audio"), None)
            if stream is None:
                raise MediaError(f"{path.name} contains no audio stream")
            if stream.duration is not None and stream.time_base is not None:
                return float(stream.duration * stream.time_base)
            if container.duration is not None:
                return container.duration / 1_000_000
            end = 0.0
            for frame in container.decode(stream):
                if frame.time is not None:
                    end = frame.time + frame.samples / frame.sample_rate
            return end
    except av.error.FFmpegError as exc:
        raise MediaError(f"Could not read audio {path.name}: {exc}") from exc
