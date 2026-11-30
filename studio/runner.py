"""Runs one Studio job in the background (started detached by the Studio app).

1. ScriptSync makes the video exactly like before (its own CLI, unchanged).
2. The enhancer watches it read-only, and when the MP4 is ready lets AI plan + render
   the enhanced video.
Progress is written to <job>/job.json and the two log files; the app only reads them.
Closing the browser or the app window does not stop this process.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
VENV = ROOT / ".venv" / "Scripts"
FLASH_ENV = Path(r"E:\flash-ai\.env")
# hidden console for the child programs: no window pops up, and nothing can close it
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def _save(job_dir: Path, **changes) -> dict:
    path = job_dir / "job.json"
    job = json.loads(path.read_text(encoding="utf-8"))
    job.update(changes)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(job, indent=1), encoding="utf-8")
    os.replace(tmp, path)
    return job


def _env() -> dict:
    env = dict(os.environ)
    env.update({"HF_HOME": r"E:\tools\hf-cache", "HF_HUB_DISABLE_SYMLINKS_WARNING": "1",
                "TMP": r"E:\tools\tmp", "TEMP": r"E:\tools\tmp", "PYTHONIOENCODING": "utf-8",
                "ENHANCER_WORKERS": env.get("ENHANCER_WORKERS", "2")})
    if FLASH_ENV.exists():  # free AI keys from Flash AI (stay on this laptop)
        for line in FLASH_ENV.read_text(encoding="utf-8").splitlines():
            if "=" in line and not line.lstrip().startswith("#"):
                k, v = line.split("=", 1)
                if k.strip().isupper() and v.strip():
                    env[k.strip()] = v.strip()
    return env


def main(job_dir: Path) -> None:
    job = json.loads((job_dir / "job.json").read_text(encoding="utf-8"))
    out = job_dir / "output"
    env = _env()
    _save(job_dir, status="running", runner_pid=os.getpid(), started=time.time())
    try:
        if job.get("tts"):  # 0) make the voice-over from the script first
            with open(job_dir / "tts.log", "w", encoding="utf-8", errors="replace") as log0:
                code = subprocess.call([str(VENV / "python.exe"), str(ROOT / "studio" / "voice.py"), job["script"],
                                        job["audio"], job["tts"]["voice"], str(job["tts"].get("rate", 0)),
                                        str(job["tts"].get("pitch", 0))],
                                       stdout=log0, stderr=subprocess.STDOUT, env=env, cwd=str(ROOT),
                                       creationflags=NO_WINDOW)
            if code != 0 or not Path(job["audio"]).exists():
                _save(job_dir, status="failed", error="Could not create the voice-over (internet needed — see tts log)",
                      finished=time.time())
                return
        with open(job_dir / "scriptsync.log", "w", encoding="utf-8", errors="replace") as log1:
            ss = subprocess.Popen([str(VENV / "scriptsync.exe"), "run", "-a", job["audio"], "-s", job["script"],
                                   "-i", job["images"], "-o", str(out), "-e", "mp4", "-m", job["model"],
                                   "-l", job["language"]], stdout=log1, stderr=subprocess.STDOUT, env=env,
                                  cwd=str(ROOT), creationflags=NO_WINDOW)
            _save(job_dir, scriptsync_pid=ss.pid)
            enh_code = 0
            if job.get("ai", True):
                with open(job_dir / "enhancer.log", "w", encoding="utf-8", errors="replace") as log2:
                    enh = subprocess.Popen([str(VENV / "python.exe"), "-m", "enhancer", "auto", "--audio", job["audio"],
                                            "--out", str(out), "--pid", str(ss.pid),
                                            "--style", job.get("style", "subtle")],
                                           stdout=log2, stderr=subprocess.STDOUT, env=env, cwd=str(ROOT),
                                           creationflags=NO_WINDOW)
                    _save(job_dir, enhancer_pid=enh.pid)
                    enh_code = enh.wait()
            ss_code = ss.wait()
        if ss_code != 0:
            _save(job_dir, status="failed", error="ScriptSync could not make the video (see its log)",
                  finished=time.time())
        elif enh_code != 0:
            _save(job_dir, status="failed", error="The video was made, but the AI enhancer stopped (see its log)",
                  finished=time.time())
        else:
            _save(job_dir, status="done", finished=time.time())
    except Exception as exc:  # noqa: BLE001
        _save(job_dir, status="failed", error=str(exc), finished=time.time())


def remake(job_dir: Path) -> None:
    """Only the AI part again (new style) on an already finished ScriptSync video."""
    job = json.loads((job_dir / "job.json").read_text(encoding="utf-8"))
    out = job_dir / "output"
    _save(job_dir, status="running", runner_pid=os.getpid(), started=time.time(), finished=None, error=None,
          ai=True)
    try:
        with open(job_dir / "enhancer.log", "w", encoding="utf-8", errors="replace") as log2:
            enh = subprocess.Popen([str(VENV / "python.exe"), "-m", "enhancer", "enhance", "--out", str(out),
                                    "--style", job.get("style", "subtle")],
                                   stdout=log2, stderr=subprocess.STDOUT, env=_env(), cwd=str(ROOT),
                                   creationflags=NO_WINDOW)
            _save(job_dir, enhancer_pid=enh.pid)
            code = enh.wait()
        if code != 0:
            _save(job_dir, status="failed", error="The AI enhancer stopped (see its log)", finished=time.time())
        else:
            _save(job_dir, status="done", finished=time.time())
    except Exception as exc:  # noqa: BLE001
        _save(job_dir, status="failed", error=str(exc), finished=time.time())


if __name__ == "__main__":
    if len(sys.argv) > 2 and sys.argv[2] == "remake":
        remake(Path(sys.argv[1]).resolve())
    else:
        main(Path(sys.argv[1]).resolve())
