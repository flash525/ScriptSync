"""Watch the existing ScriptSync run without touching it.

Read-only: it only looks at which files exist, how big they are and whether the
final MP4 is complete. It writes its own `enhancer_status.json` in the output folder
and returns once the export is ready (or the tool's process died).
"""

from __future__ import annotations

import json
import logging
import os
import subprocess
import time
from pathlib import Path
from typing import Optional

from .util import ffprobe_duration

log = logging.getLogger(__name__)

STAGES = ["inputs", "transcript", "timeline", "export", "ready"]


def _alive(pid: Optional[int]) -> bool:
    if not pid:
        return True
    if os.name == "nt":
        out = subprocess.run(["tasklist", "/FI", f"PID eq {pid}"], capture_output=True, text=True).stdout
        return str(pid) in out
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


def snapshot(audio: Path, out_dir: Path, mp4_name: str) -> dict:
    """What exists right now."""
    words = sorted(audio.parent.glob(audio.name + ".*.words.json")) if audio.exists() else []
    timeline = out_dir / "timeline.json"
    mp4 = out_dir / mp4_name
    s = {
        "inputs": audio.exists(),
        "transcript": bool(words),
        "timeline": timeline.exists(),
        "export": mp4.exists() and mp4.stat().st_size > 0,
        "mp4_bytes": mp4.stat().st_size if mp4.exists() else 0,
    }
    return s


def watch(audio: Path, out_dir: Path, mp4_name: Optional[str] = None, pid: Optional[int] = None,
          poll: float = 5.0, timeout: float = 6 * 3600) -> dict:
    """Block until the existing tool's MP4 is complete. Returns the final status."""
    mp4_name = mp4_name or f"{audio.stem}.mp4"
    out_dir.mkdir(parents=True, exist_ok=True)
    status_path = out_dir / "enhancer_status.json"
    log_lines: list[dict] = []
    last_stage = None
    stable = 0
    last_size = -1
    t0 = time.time()
    while True:
        s = snapshot(audio, out_dir, mp4_name)
        stage = "inputs"
        for name in ("transcript", "timeline", "export"):
            if s[name]:
                stage = name
        ready = False
        if s["export"]:
            stable = stable + 1 if s["mp4_bytes"] == last_size else 0
            last_size = s["mp4_bytes"]
            tool_done = not _alive(pid) if pid else stable >= 2
            if tool_done:
                dur = ffprobe_duration(out_dir / mp4_name)
                tl = json.loads((out_dir / "timeline.json").read_text(encoding="utf-8")) if s["timeline"] else {}
                ready = dur is not None and abs(dur - float(tl.get("duration", dur))) < 1.0
                if not ready and pid and not _alive(pid):
                    raise RuntimeError(f"ScriptSync finished but {mp4_name} looks incomplete (duration {dur})")
        if ready:
            stage = "ready"
        if stage != last_stage:
            entry = {"stage": stage, "at_seconds": round(time.time() - t0, 1)}
            log_lines.append(entry)
            log.info("observer: %s  (%.0fs)", stage, time.time() - t0)
            last_stage = stage
        pending = STAGES[STAGES.index(stage) + 1:]
        status_path.write_text(json.dumps({"stage": stage, "done": STAGES[:STAGES.index(stage) + 1],
                                           "pending": pending, "files": s, "history": log_lines},
                                          indent=1), encoding="utf-8")
        if ready:
            return {"stage": stage, "history": log_lines}
        if pid and not _alive(pid) and not s["export"]:
            raise RuntimeError("ScriptSync stopped before the MP4 was written (see its log)")
        if time.time() - t0 > timeout:
            raise TimeoutError("ScriptSync did not finish in time")
        time.sleep(poll)
