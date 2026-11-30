"""ScriptSync Studio — one screen: upload, press Start, watch every step, see both videos.

The work runs in a separate background process (studio/runner.py), so closing this
browser tab does not stop it. Re-open the app any time to see progress and results.
Run:  streamlit run studio/app.py
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path

import streamlit as st

ROOT = Path(__file__).resolve().parents[1]
JOBS = ROOT / "studio_jobs"
PY = ROOT / ".venv" / "Scripts" / "python.exe"
AUDIO_TYPES = ["mp3", "wav", "m4a", "aac", "flac", "ogg"]
IMAGE_TYPES = ["png", "jpg", "jpeg", "webp", "bmp"]
LANGS = {"English": ("en", "small.en"), "Urdu": ("ur", "small"), "Hindi": ("hi", "small"),
         "Auto-detect": ("auto", "small")}

st.set_page_config(page_title="ScriptSync Studio", page_icon="🎬", layout="wide")
st.markdown("""<style>
.step {display:flex; gap:.7rem; align-items:flex-start; padding:.55rem .8rem; border-radius:10px; margin:.25rem 0;
       border:1px solid rgba(128,128,128,.25);}
.step.done {background:rgba(34,197,94,.10); border-color:rgba(34,197,94,.45);}
.step.now  {background:rgba(59,130,246,.12); border-color:rgba(59,130,246,.6);}
.step.fail {background:rgba(239,68,68,.12); border-color:rgba(239,68,68,.6);}
.step .ic {font-size:1.25rem; width:1.6rem; text-align:center;}
.step .t {font-weight:600;} .step .d {opacity:.75; font-size:.9rem;}
</style>""", unsafe_allow_html=True)


# ------------------------------------------------------------------ helpers

def jobs() -> list[Path]:
    JOBS.mkdir(exist_ok=True)
    return sorted([p for p in JOBS.iterdir() if (p / "job.json").exists()], key=lambda p: p.stat().st_mtime,
                  reverse=True)


def load(job_dir: Path) -> dict:
    try:
        return json.loads((job_dir / "job.json").read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001 - file being rewritten
        time.sleep(0.2)
        return json.loads((job_dir / "job.json").read_text(encoding="utf-8"))


def read(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8", errors="replace")
    except FileNotFoundError:
        return ""


def last_pct(text: str, label: str) -> int | None:
    found = re.findall(label + r"[^\n\r]*?(\d{1,3})%", text)
    return int(found[-1]) if found else None


def pid_alive(pid: int | None) -> bool:
    if not pid:
        return False
    out = subprocess.run(["tasklist", "/FI", f"PID eq {pid}", "/NH"], capture_output=True, text=True).stdout
    return str(pid) in out


def safe_name(name: str) -> str:
    return re.sub(r"[^\w\-]+", "-", name.strip()).strip("-")[:40] or "video"


def start_job(name, audio, script, images, lang_label, ai) -> Path:
    lang, model = LANGS[lang_label]
    job_dir = JOBS / f"{time.strftime('%Y%m%d-%H%M%S')}_{safe_name(name)}"
    (job_dir / "inputs" / "images").mkdir(parents=True)
    a = job_dir / "inputs" / Path(audio.name).name
    a.write_bytes(audio.getbuffer())
    s = job_dir / "inputs" / Path(script.name).name
    s.write_bytes(script.getbuffer())
    for f in images:
        (job_dir / "inputs" / "images" / Path(f.name).name).write_bytes(f.getbuffer())
    job = {"name": name or a.stem, "audio": str(a), "script": str(s), "images": str(job_dir / "inputs" / "images"),
           "language": lang, "model": model, "language_label": lang_label, "ai": ai, "status": "starting",
           "created": time.time(), "n_images": len(images)}
    (job_dir / "job.json").write_text(json.dumps(job, indent=1), encoding="utf-8")
    flags = 0
    if os.name == "nt":
        flags = subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.CREATE_NO_WINDOW
    subprocess.Popen([str(PY), str(ROOT / "studio" / "runner.py"), str(job_dir)], cwd=str(ROOT),
                     creationflags=flags, close_fds=True, stdin=subprocess.DEVNULL,
                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    return job_dir


def model_events(enh_log: str) -> list[str]:
    out = []
    for line in enh_log.splitlines():
        m = re.search(r"WARNING (\S+?): (.+?) - trying the next model", line)
        if m:
            out.append(f"⚠️ {m[1]} — {m[2]}, trying the next one")
            continue
        m = re.search(r"WARNING model (\S+) failed: (.{0,80})", line)
        if m:
            out.append(f"⚠️ {m[1]} — not available, trying the next one")
            continue
        m = re.search(r"model (\S+) answered in ([\d.]+)s", line)
        if m:
            out.append(f"✅ {m[1]} answered ({float(m[2]):.0f}s)")
        if "AI director unavailable" in line:
            out.append("ℹ️ No AI reachable for some scenes — rules decided them")
    return out


def steps_for(job_dir: Path, job: dict) -> list[dict]:
    out = job_dir / "output"
    ss_log = read(job_dir / "scriptsync.log")
    enh_log = read(job_dir / "enhancer.log")
    audio = Path(job["audio"])
    has_words = any(audio.parent.glob(audio.name + ".*.words.json"))
    has_timeline = (out / "timeline.json").exists()
    mp4 = out / f"{audio.stem}.mp4"
    ready = '"stage": "ready"' in read(out / "enhancer_status.json") or "1/3 analyzing" in enh_log
    planning = "2/3 AI director" in enh_log
    rendering = "3/3 rendering" in enh_log
    finished = "done:" in enh_log
    failed = job.get("status") == "failed"

    tr = last_pct(ss_log, "Transcribing")
    rd = last_pct(ss_log, "Rendering MP4")
    er = re.findall(r"INFO\s+(\d{1,3})%", enh_log)
    er = int(er[-1]) if er else None
    loading = "Loading Whisper model" in ss_log

    s = [
        {"t": "Files saved", "d": f"voice, script, {job.get('n_images', '?')} images", "state": "done"},
        {"t": "Listening to the voice-over",
         "d": "speech-to-text (first time downloads the speech model)" if not has_words else "done",
         "state": "done" if has_words else "now", "pct": tr if not has_words else None,
         "extra": "loading speech model…" if loading and tr is None and not has_words else ""},
        {"t": "Matching script parts to the voice", "d": "each image gets its exact start time",
         "state": "done" if has_timeline else ("now" if has_words else "wait")},
        {"t": "Making the video (original ScriptSync)", "d": mp4.name,
         "state": "done" if mp4.exists() and (ready or not job.get("ai", True) and job.get("status") == "done")
         else ("now" if has_timeline else "wait"), "pct": rd if has_timeline and not ready else None},
    ]
    if job.get("ai", True):
        s += [
            {"t": "AI watching (does not touch anything)", "d": "waits until the video is completely ready",
             "state": "done" if ready else ("now" if (job_dir / "enhancer.log").exists() else "wait")},
            {"t": "AI looking at every scene and planning the edit",
             "d": "zoom, pan, transitions, punch-ins, colour look",
             "state": "done" if rendering else ("now" if planning or ready else "wait"),
             "events": model_events(enh_log)},
            {"t": "Rendering the enhanced video", "d": f"{audio.stem}_enhanced.mp4",
             "state": "done" if finished else ("now" if rendering else "wait"), "pct": er if rendering and not finished
             else None},
        ]
    s.append({"t": "Finished", "d": "", "state": "done" if job.get("status") == "done" else "wait"})
    if failed:
        for x in s:
            if x["state"] == "now":
                x["state"] = "fail"
                x["d"] = job.get("error", "stopped")
                break
    return s


def draw_steps(steps: list[dict]) -> None:
    icons = {"done": "✅", "now": "⏳", "wait": "⬜", "fail": "❌"}
    for x in steps:
        st.markdown(f"<div class='step {x['state']}'><div class='ic'>{icons[x['state']]}</div>"
                    f"<div><div class='t'>{x['t']}</div><div class='d'>{x.get('d', '')} "
                    f"{x.get('extra', '')}</div></div></div>", unsafe_allow_html=True)
        if x["state"] == "now" and x.get("pct") is not None:
            st.progress(min(100, x["pct"]) / 100, text=f"{x['pct']}%")
        if x.get("events") and x["state"] in ("now", "done", "fail"):
            with st.container(border=False):
                for e in x["events"][-8:]:
                    st.caption(e)


def plan_table(job_dir: Path) -> None:
    plan_path = job_dir / "output" / "enhanced" / "plan.json"
    if not plan_path.exists():
        return
    data = json.loads(plan_path.read_text(encoding="utf-8"))
    rows = []
    for p, s in zip(data["plan"], data["scenes"]):
        extras = []
        if p.get("entry") == "pop":
            extras.append("pop")
        if p.get("punch_times"):
            extras.append("punch-in: " + ", ".join(p.get("punch_words", [])))
        if p.get("shake"):
            extras.append("shake")
        rows.append({"Scene": s["index"], "Time": f"{s['start']:.1f}–{s['end']:.1f}s",
                     "Camera": f"{p['motion']} ({p['intensity']})",
                     "Transition in": p["transition_in"], "Extras": ", ".join(extras), "Look": p["look"],
                     "Mood": p.get("mood", ""), "Decided by": p.get("source", "")})
    st.dataframe(rows, hide_index=True, use_container_width=True)


# ------------------------------------------------------------------ sidebar

st.sidebar.title("🎬 ScriptSync Studio")
if st.sidebar.button("➕ New video", use_container_width=True, type="primary"):
    st.session_state.pop("job", None)
    st.rerun()
st.sidebar.markdown("**Your videos**")
for jd in jobs()[:30]:
    j = load(jd)
    icon = {"done": "✅", "failed": "❌"}.get(j.get("status"), "⏳")
    if st.sidebar.button(f"{icon} {j.get('name', jd.name)}", key=f"j_{jd.name}", use_container_width=True):
        st.session_state["job"] = str(jd)
        st.rerun()
st.sidebar.caption("Work runs in the background — you can close this tab and come back later.")


# ------------------------------------------------------------------ new video page

if "job" not in st.session_state:
    st.title("New video")
    st.write("Put your three things below, then press **Start**. Everything else is automatic: the video is made, "
             "then AI adds zooms, transitions and effects.")
    c1, c2 = st.columns(2)
    with c1:
        st.subheader("① Voice-over")
        audio = st.file_uploader("Your narration (mp3, wav, m4a …)", type=AUDIO_TYPES)
        st.subheader("② Script")
        script = st.file_uploader("Script .docx with numbered parts (1, 2, 3 …)", type=["docx"])
    with c2:
        st.subheader("③ Images")
        images = st.file_uploader("All images, named by part number: 1.png, 2.png, 3.png …", type=IMAGE_TYPES,
                                  accept_multiple_files=True)
        if images:
            st.caption(f"{len(images)} images selected")
    st.subheader("④ Settings")
    s1, s2, s3 = st.columns([2, 2, 3])
    name = s1.text_input("Video name", value=Path(audio.name).stem if audio else "")
    lang = s2.selectbox("Voice language", list(LANGS))
    ai = s3.toggle("AI effects (zoom, transitions, animations)", value=True)
    missing = [n for n, v in (("voice-over", audio), ("script", script), ("images", images)) if not v]
    if missing:
        st.info("Still needed: " + ", ".join(missing))
    if st.button("▶ Start", type="primary", disabled=bool(missing), use_container_width=True):
        with st.spinner("Saving files…"):
            st.session_state["job"] = str(start_job(name, audio, script, images, lang, ai))
        st.rerun()
    st.stop()


# ------------------------------------------------------------------ job page

job_dir = Path(st.session_state["job"])
job = load(job_dir)
st.title(job.get("name", job_dir.name))
st.caption(f"{job.get('language_label', '')} voice · AI effects {'on' if job.get('ai', True) else 'off'} · "
           f"folder: {job_dir}")


def panel(j: dict) -> bool:
    running = j.get("status") in ("starting", "running")
    if running and j.get("runner_pid") and not pid_alive(j["runner_pid"]):
        j["status"], j["error"] = "failed", "The background process stopped unexpectedly (laptop restarted?)"
        running = False
    t0 = j.get("started") or j.get("created", time.time())
    t1 = j.get("finished") or time.time()
    left, right = st.columns([3, 2])
    with left:
        st.subheader("Progress")
        draw_steps(steps_for(job_dir, j))
        st.caption(f"Time: {int((t1 - t0) // 60)} min {int((t1 - t0) % 60)} s")
    with right:
        st.subheader("Details")
        with st.expander("ScriptSync log", expanded=False):
            st.code(read(job_dir / "scriptsync.log")[-3000:] or "(empty)")
        with st.expander("AI enhancer log", expanded=running):
            st.code(read(job_dir / "enhancer.log")[-3000:] or "(waiting for the video)")
    return running


@st.fragment(run_every=3)
def live() -> None:
    if not panel(load(job_dir)):
        st.rerun(scope="app")   # finished: redraw the page with the videos


j = load(job_dir)
if j.get("status") in ("starting", "running") and (not j.get("runner_pid") or pid_alive(j["runner_pid"])):
    live()
else:
    panel(j)
    out = job_dir / "output"
    stem = Path(j["audio"]).stem
    orig, enh = out / f"{stem}.mp4", out / "enhanced" / f"{stem}_enhanced.mp4"
    if j.get("status") == "failed":
        st.error(j.get("error", "Something went wrong — open the logs on the right."))
    st.divider()
    st.subheader("Result")
    v1, v2 = st.columns(2)
    with v1:
        st.markdown("**Original (ScriptSync)**")
        if orig.exists():
            st.video(str(orig))
    with v2:
        st.markdown("**AI enhanced**")
        if enh.exists():
            st.video(str(enh))
        elif j.get("ai", True):
            st.caption("not made")
    b1, b2 = st.columns(2)
    if b1.button("📂 Open the video folder", use_container_width=True):
        os.startfile(str(out))  # noqa: S606 - local app
    if enh.exists() and b2.button("📂 Open the AI video folder", use_container_width=True):
        os.startfile(str(enh.parent))  # noqa: S606
    st.subheader("What the AI did, scene by scene")
    plan_table(job_dir)
