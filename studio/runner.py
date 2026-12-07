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
ENV_FILES = [ROOT / ".env", Path(r"E:\flash-ai\.env")]  # optional free AI keys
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


def _last_error(log: Path) -> str:
    """The most useful last line of a log, for the app (not a generic guess)."""
    try:
        lines = [x.strip() for x in log.read_text(encoding="utf-8", errors="replace").splitlines() if x.strip()]
    except OSError:
        return "see the log"
    for x in reversed(lines):
        if any(w in x for w in ("Error", "error", "failed", "Exception")):
            return x[:220]
    return (lines[-1][:220] if lines else "see the log")


def _env() -> dict:
    env = dict(os.environ)
    # HF_HOME / TMP come from the launcher (inherited); only fill in safe defaults here
    env.update({"HF_HUB_DISABLE_SYMLINKS_WARNING": "1", "PYTHONIOENCODING": "utf-8",
                "ENHANCER_WORKERS": env.get("ENHANCER_WORKERS", "2")})
    for env_file in [f for f in ENV_FILES if f.exists()]:  # free AI keys (stay on this computer)
        for line in env_file.read_text(encoding="utf-8").splitlines():
            if "=" in line and not line.lstrip().startswith("#"):
                k, v = line.split("=", 1)
                if k.strip().isupper() and v.strip():
                    env[k.strip()] = v.strip()
    return env


def main(job_dir: Path) -> None:
    job = json.loads((job_dir / "job.json").read_text(encoding="utf-8"))
    out = job_dir / "output"
    env = _env()
    _save(job_dir, status="running", runner_pid=os.getpid(), error=None, warning=None, finished=None,
          started=job.get("started") or time.time(), resumed=time.time() if job.get("started") else None)
    try:
        tts_state = Path(job["audio"]).parent / "_tts" / "state.json"
        tts_done = Path(job["audio"]).exists() and '"state": "done"' in (
            tts_state.read_text(encoding="utf-8") if tts_state.exists() else "")
        if job.get("tts") and not tts_done:  # 0) make the voice-over from the script first (resumes by itself)
            _save(job_dir, step="voice")
            with open(job_dir / "tts.log", "a", encoding="utf-8", errors="replace") as log0:
                log0.write(f"--- start {time.strftime('%H:%M:%S')}\n")
                log0.flush()
                code = subprocess.call([str(VENV / "python.exe"), str(ROOT / "studio" / "voice.py"), job["script"],
                                        job["audio"], job["tts"]["voice"], str(job["tts"].get("rate", 0)),
                                        str(job["tts"].get("pitch", 0))],
                                       stdout=log0, stderr=subprocess.STDOUT, env=env, cwd=str(ROOT),
                                       creationflags=NO_WINDOW)
            if code != 0 or not Path(job["audio"]).exists():
                _save(job_dir, status="failed", finished=time.time(),
                      error="Could not create the voice-over: " + _last_error(job_dir / "tts.log")
                      + " — press Resume, finished parts are kept")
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
            _save(job_dir, status="failed", finished=time.time(),
                  error="ScriptSync could not make the video: " + _last_error(job_dir / "scriptsync.log"))
        elif enh_code != 0:  # the original video is fine: don't count the whole job as failed
            _save(job_dir, status="done", finished=time.time(),
                  warning="Your video is ready. Only the optional AI version stopped — use 'Try another style' to retry.")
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


def edit_task(job_dir: Path, kind: str) -> None:
    """Editor jobs in the background: AI recommendations, a fast full preview, or the final export.
    Status in <output>/edits/task.json, log in <output>/edits/task.log."""
    import logging
    out = job_dir / "output"
    ed = out / "edits"
    ed.mkdir(exist_ok=True)
    os.environ.update(_env())
    sys.path.insert(0, str(ROOT))
    task_path = ed / "task.json"

    def save(**kw):
        cur = json.loads(task_path.read_text(encoding="utf-8")) if task_path.exists() else {}
        cur.update(kw)
        tmp = task_path.with_suffix(".tmp")
        tmp.write_text(json.dumps(cur, indent=1), encoding="utf-8")
        os.replace(tmp, task_path)

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s", datefmt="%H:%M:%S",
                        handlers=[logging.FileHandler(ed / "task.log", mode="w", encoding="utf-8")], force=True)
    save(kind=kind, status="running", pid=os.getpid(), started=time.time(), error=None, result=None)
    try:
        if kind == "recommend":
            from enhancer.analyze import analyze
            from enhancer.director import direct
            from enhancer.editdoc import from_plan_item
            from enhancer.router import Router
            tl = json.loads((out / "timeline.json").read_text(encoding="utf-8"))
            mp4 = out / f"{Path(tl['audio_path']).stem}.mp4"
            _tl, scenes = analyze(out, mp4, ed)
            router = Router()
            plan, info = direct(scenes, router, style_name="subtle")
            items = [{"index": p["scene"], "fields": from_plan_item(p), "why": p.get("mood", ""),
                      "source": p.get("source", "")} for p in plan]
            (ed / "recommendations.json").write_text(json.dumps(
                {"items": items, "models": info.get("models_used", []), "at": time.time(),
                 "attempts": router.attempts}, indent=1), encoding="utf-8")
            save(status="done", finished=time.time(), result="recommendations.json")
        elif kind in ("preview", "export"):
            from enhancer.editdoc import render_edit
            renders = ed / "renders"
            renders.mkdir(exist_ok=True)
            if kind == "preview":
                dest = renders / "preview_full.mp4"
                render_edit(out, dest, size=(960, 540), fps=24, workers=2, preset="ultrafast", crf=26)
            else:
                n = len(list(renders.glob("edited_v*.mp4"))) + 1
                dest = renders / f"edited_v{n}.mp4"
                render_edit(out, dest, workers=2)
                from enhancer.editdoc import EditStore, sound_placements
                from enhancer.sounds import credits_text
                credits = credits_text([p["id"] for p in sound_placements(EditStore(out).doc())])
                if credits:  # CC-BY sounds/music: paste this into the video description
                    (renders / f"edited_v{n}_credits.txt").write_text(credits + "\n", encoding="utf-8")
                (renders / f"edited_v{n}.json").write_text((ed / "edit.json").read_text(encoding="utf-8"),
                                                           encoding="utf-8")
            save(status="done", finished=time.time(), result=str(dest))
    except Exception as exc:  # noqa: BLE001
        logging.exception("task failed")
        save(status="failed", finished=time.time(), error=str(exc)[:500])


if __name__ == "__main__":
    if len(sys.argv) > 2 and sys.argv[2] == "remake":
        remake(Path(sys.argv[1]).resolve())
    elif len(sys.argv) > 3 and sys.argv[2] == "edit":
        edit_task(Path(sys.argv[1]).resolve(), sys.argv[3])
    else:
        main(Path(sys.argv[1]).resolve())
