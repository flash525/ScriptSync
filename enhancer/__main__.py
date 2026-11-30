"""Enhancer: waits for ScriptSync's finished video, then lets AI plan and apply the edit.

  python -m enhancer watch   --audio A --out OUT [--pid PID]   only observe (read-only)
  python -m enhancer enhance --out OUT                           analyze + AI plan + render
  python -m enhancer auto    --audio A --out OUT [--pid PID]   watch, then enhance

Results go to OUT/enhanced/: <name>_enhanced.mp4, plan.json, report.md.
The tool's own files are never changed.
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import subprocess
import time
from pathlib import Path

from . import styles
from .analyze import analyze, scenes_json
from .director import direct
from .observer import watch
from .render import SUPER, render
from .router import Router
from .util import ffmpeg

log = logging.getLogger("enhancer")


def _sources(timeline: dict, scenes, mp4: Path, work: Path) -> list[str]:
    """Picture for each scene at 1.5x size: the original image (fitted like the tool) or, if it is
    not available, a full-size frame from the finished MP4."""
    from scriptsync.images import render_frame
    from scriptsync.models import FitMode

    st = timeline["settings"]
    W, H = int(st["width"]), int(st["height"])
    mode = FitMode(st.get("fit_mode", "fit"))
    out = []
    for s in scenes:
        src = s.image_path
        if src and Path(src).is_file():
            out.append(str(render_frame(src, work / "bases", int(W * SUPER), int(H * SUPER), mode)))
        else:
            target = work / "bases" / f"frame_{s.index:03d}.png"
            target.parent.mkdir(parents=True, exist_ok=True)
            t = s.start + s.duration / 2
            subprocess.run([ffmpeg(), "-v", "error", "-y", "-ss", f"{t:.3f}", "-i", str(mp4), "-frames:v", "1",
                            str(target)], check=True)
            out.append(str(target))
    return out


def enhance(out_dir: Path, mp4_name: str | None = None, use_ai: bool = True, workers: int | None = None,
            style_name: str | None = None) -> Path:
    style = styles.get(style_name)
    t0 = time.time()
    timeline_path = out_dir / "timeline.json"
    tl = json.loads(timeline_path.read_text(encoding="utf-8"))
    mp4 = out_dir / (mp4_name or f"{Path(tl['audio_path']).stem}.mp4")
    work = out_dir / "enhanced"
    work.mkdir(exist_ok=True)

    log.info("1/3 analyzing the finished video")
    timeline, scenes = analyze(out_dir, mp4, work)

    log.info("2/3 AI director is planning the edit")
    router = Router() if use_ai else None
    plan, info = direct(scenes, router, use_ai=use_ai, style_name=style_name)
    t_plan = time.time()

    st = timeline["settings"]
    sources = _sources(timeline, scenes, mp4, work)
    job_scenes = []
    for i, (s, p) in enumerate(zip(scenes, plan)):
        tin = p["transition_seconds"]
        tout = plan[i + 1]["transition_seconds"] if i + 1 < len(plan) else 0.0
        job_scenes.append({"start": s.start, "end": s.end, "source": sources[i], "motion": p["motion"],
                           "amount": p["amount"], "focus": p["focus"], "box": p["subject_box"],
                           "entry": p["entry"], "pop": style["pop"],
                           "punch_times": p["punch_times"], "punch": style["punch"],
                           "punch_secs": style["punch_secs"], "shake": p["shake"], "shake_amp": style["shake"],
                           "look": p["look"], "grade": style["grade"], "vignette": style["vignette"],
                           "transition": p["transition_in"], "tin": tin, "tout": tout})
    job = {"W": int(st["width"]), "H": int(st["height"]), "fps": int(st.get("fps", 30)),
           "duration": float(timeline["duration"]), "scenes": job_scenes}
    (work / "plan.json").write_text(json.dumps({"plan": plan, "ai": info, "router_attempts":
                                                (router.attempts if router else []),
                                                "scenes": scenes_json(scenes)}, indent=1), encoding="utf-8")

    log.info("3/3 rendering the enhanced video")
    out_mp4 = work / f"{mp4.stem}_enhanced.mp4"
    render(job, mp4, out_mp4, workers=workers)
    _report(work / "report.md", plan, info, router, scenes, time.time() - t0, t_plan - t0, out_mp4)
    log.info("done: %s (%.0fs)", out_mp4, time.time() - t0)
    return out_mp4


def _report(path: Path, plan, info, router, scenes, total, plan_secs, out_mp4) -> None:
    lines = [f"# Enhanced video report", "", f"Output: `{out_mp4.name}`", "",
             f"- Scenes: {len(scenes)}", f"- Style: {info.get('style', '')}",
             f"- Decided by: {', '.join(info['models_used']) or 'rules only (no AI reachable)'}",
             f"- Planning time: {plan_secs:.0f}s, total time: {total:.0f}s", ""]
    if router and router.attempts:
        lines += ["## Model attempts", ""] + [
            f"- {a['model']}: {'OK' if a['ok'] else 'failed - ' + a.get('error', '')[:120]} ({a['seconds']}s)"
            for a in router.attempts] + [""]
    lines += ["## Edit per scene", "", "| # | time | motion | transition in | extras | look | mood | by |",
              "|---|---|---|---|---|---|---|---|"]
    for p, s in zip(plan, scenes):
        extras = []
        if p["entry"] == "pop":
            extras.append("pop")
        if p["punch_times"]:
            extras.append("punch: " + ", ".join(p["punch_words"]))
        if p["shake"]:
            extras.append("shake")
        lines.append(f"| {s.index} | {s.start:.1f}-{s.end:.1f} | {p['motion']} ({p['intensity']}) | "
                     f"{p['transition_in']} {p['transition_seconds']}s | {', '.join(extras)} | {p['look']} | "
                     f"{p['mood']} | {p['source']} |")
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s", datefmt="%H:%M:%S")
    ap = argparse.ArgumentParser(prog="enhancer")
    ap.add_argument("command", choices=["watch", "enhance", "auto"])
    ap.add_argument("--out", required=True, type=Path, help="ScriptSync output folder")
    ap.add_argument("--audio", type=Path, help="voice-over given to ScriptSync (for watching)")
    ap.add_argument("--mp4", help="name of ScriptSync's MP4 (default <audio name>.mp4)")
    ap.add_argument("--pid", type=int, help="ScriptSync process id to watch")
    ap.add_argument("--no-ai", action="store_true", help="rules only")
    ap.add_argument("--workers", type=int)
    ap.add_argument("--style", choices=list(styles.STYLES), default=styles.DEFAULT,
                    help="subtle (default), cinematic or energetic")
    a = ap.parse_args()
    if a.command in ("watch", "auto"):
        if not a.audio:
            ap.error("--audio is needed to watch")
        watch(a.audio.resolve(), a.out.resolve(), a.mp4, a.pid)
    if a.command in ("enhance", "auto"):
        enhance(a.out.resolve(), a.mp4, use_ai=not a.no_ai, workers=a.workers, style_name=a.style)


if __name__ == "__main__":
    main()
