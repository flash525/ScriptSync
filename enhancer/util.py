from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path
from typing import Optional


def ffmpeg() -> str:
    exe = shutil.which("ffmpeg")
    if exe:
        return exe
    from scriptsync.media import find_ffmpeg  # bundled binary fallback (read-only use of the tool)
    return find_ffmpeg()


def ffprobe() -> Optional[str]:
    return shutil.which("ffprobe")


def ffprobe_duration(path: Path) -> Optional[float]:
    """Container duration in seconds, or None if the file is not a finished video."""
    probe = ffprobe()
    if probe:
        r = subprocess.run([probe, "-v", "error", "-show_entries", "format=duration", "-of", "json", str(path)],
                           capture_output=True, text=True)
        try:
            return float(json.loads(r.stdout)["format"]["duration"])
        except Exception:  # noqa: BLE001
            return None
    r = subprocess.run([ffmpeg(), "-hide_banner", "-i", str(path)], capture_output=True, text=True)
    import re
    m = re.search(r"Duration: (\d+):(\d+):([\d.]+)", r.stderr)
    return int(m[1]) * 3600 + int(m[2]) * 60 + float(m[3]) if m else None
