"""ScriptSync Studio — upload, press Start, watch every step, compare before/after.

The work runs in a separate background process (studio/runner.py), so closing this
browser tab does not stop it. Re-open the app any time to see progress and results.
Run:  streamlit run studio/app.py
"""

from __future__ import annotations

import html
import json
import os
import re
import subprocess
import tempfile
import sys
import time
from datetime import datetime
from pathlib import Path

import streamlit as st

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from enhancer import styles as STYLES  # noqa: E402
from studio import voice as TTS  # noqa: E402
from studio.editor import editor_page  # noqa: E402

JOBS = ROOT / "studio_jobs"
PY = ROOT / ".venv" / "Scripts" / "python.exe"
AUDIO_TYPES = ["mp3", "wav", "m4a", "aac", "flac", "ogg", "mpeg", "mpga", "opus", "webm", "mp4", "wma"]
PLAIN_AUDIO = {".mp3", ".wav", ".m4a", ".aac", ".flac", ".ogg", ".opus", ".wma"}


def audio_filename(name: str) -> str:
    """'talk.mp3.mpeg' -> 'talk.mp3', 'talk.mpeg' -> 'talk.mp3' (WhatsApp/phone downloads)."""
    p = Path(Path(name).name)
    while p.suffix.lower() and p.suffix.lower() not in PLAIN_AUDIO and Path(p.stem).suffix:
        p = Path(p.stem)
    return p.name if p.suffix.lower() in PLAIN_AUDIO else p.stem + ".mp3"
IMAGE_TYPES = ["png", "jpg", "jpeg", "webp", "bmp"]
LANGS = {"English": ("en", "small.en"), "Urdu": ("ur", "small"), "Hindi": ("hi", "small"),
         "Auto-detect": ("auto", "small")}
STYLE_CARDS = {
    "subtle": ("🎞️", "Subtle", "Original colours, slow smooth camera, clean cuts. Best for storytelling."),
    "cinematic": ("🎬", "Cinematic", "Deeper camera moves, soft film look, a few dramatic transitions."),
    "energetic": ("⚡", "Energetic", "Fast punch-ins, slides & whips, shake on action. For shorts & reels."),
}
SAMPLES = {
    "en": "This is how your video will sound. Every part of your script is read in this voice.",
    "ur": "آپ کی ویڈیو کی آواز ایسی ہوگی۔ آپ کی اسکرپٹ کا ہر حصہ اسی آواز میں پڑھا جائے گا۔",
    "hi": "आपकी वीडियो की आवाज़ ऐसी होगी। आपकी स्क्रिप्ट का हर हिस्सा इसी आवाज़ में पढ़ा जाएगा।",
}
MOTION_ICON = {"zoom_in": "🔍 zoom in", "zoom_out": "🔭 zoom out", "pan_left": "⬅️ pan left",
               "pan_right": "➡️ pan right", "pan_up": "⬆️ pan up", "pan_down": "⬇️ pan down",
               "push_in_fast": "💥 push in", "drift": "🌫️ drift", "static": "⏸ still"}

st.set_page_config(page_title="ScriptSync Studio", page_icon="🎬", layout="wide")

CSS = """
<style>
@import url('https://fonts.googleapis.com/css2?family=Inter:wght@400;500;600;700;800&display=swap');
:root { --acc:#8b5cf6; --acc2:#ec4899; --ok:#22c55e; --run:#38bdf8; --bad:#ef4444; --line:rgba(148,163,184,.18);
        --card:rgba(255,255,255,.035); }
html, body, [class*="css"], .stMarkdown, button, input, textarea { font-family: 'Inter', system-ui, sans-serif !important; }
.block-container { padding-top: 1.6rem; max-width: 1280px; }
#MainMenu, footer, header [data-testid="stToolbar"] { visibility: hidden; }

.hero { position:relative; overflow:hidden; border-radius:22px; padding:28px 32px; margin-bottom:18px;
        background: radial-gradient(1200px 300px at 0% 0%, rgba(139,92,246,.35), transparent 60%),
                    radial-gradient(900px 300px at 100% 100%, rgba(236,72,153,.28), transparent 60%),
                    linear-gradient(135deg, #12121c, #191428); border:1px solid var(--line); }
.hero h1 { margin:0; font-size:2.1rem; font-weight:800; letter-spacing:-.02em;
           background:linear-gradient(90deg,#fff,#c4b5fd 55%,#f9a8d4); -webkit-background-clip:text; color:transparent; }
.hero p { margin:.35rem 0 0; opacity:.8; font-size:1.02rem; }
.hero .film { position:absolute; right:26px; top:18px; font-size:64px; opacity:.16; transform:rotate(-8deg); }

.card-h { display:flex; align-items:center; gap:.6rem; margin:.2rem 0 .4rem; }
.badge { width:30px; height:30px; border-radius:9px; display:grid; place-items:center; font-weight:800;
         background:linear-gradient(135deg,var(--acc),var(--acc2)); color:#fff; font-size:.95rem; }
.card-h .t { font-weight:700; font-size:1.08rem; } .card-h .s { opacity:.65; font-size:.88rem; }
.hint { opacity:.6; font-size:.85rem; margin-top:-.2rem; }
.okline { color:var(--ok); font-size:.88rem; font-weight:600; }

.tl { position:relative; margin:.4rem 0 0 .2rem; }
.tl .row { position:relative; display:flex; gap:14px; padding:0 0 16px 0; }
.tl .row:not(:last-child)::before { content:""; position:absolute; left:15px; top:32px; bottom:0; width:2px;
        background:var(--line); }
.tl .row.done:not(:last-child)::before { background:linear-gradient(var(--ok), rgba(34,197,94,.35)); }
.tl .dot { flex:0 0 32px; height:32px; border-radius:50%; display:grid; place-items:center; font-size:.95rem;
        border:2px solid var(--line); background:#14151d; z-index:1; }
.tl .done .dot { border-color:var(--ok); background:rgba(34,197,94,.15); }
.tl .now .dot { border-color:var(--run); background:rgba(56,189,248,.15); animation:pulse 1.6s infinite; }
.tl .fail .dot { border-color:var(--bad); background:rgba(239,68,68,.15); }
.tl .t { font-weight:650; margin-top:4px; } .tl .wait .t { opacity:.45; }
.tl .d { font-size:.86rem; opacity:.7; margin-top:2px; }
.tl .ev { font-size:.82rem; opacity:.8; margin-top:4px; line-height:1.5; }
.bar { height:8px; border-radius:6px; background:rgba(148,163,184,.15); overflow:hidden; margin-top:8px; max-width:420px; }
.bar > i { display:block; height:100%; background:linear-gradient(90deg,var(--run),var(--acc)); border-radius:6px;
           transition:width .6s; }
@keyframes pulse { 0%{box-shadow:0 0 0 0 rgba(56,189,248,.5)} 70%{box-shadow:0 0 0 10px rgba(56,189,248,0)}
                   100%{box-shadow:0 0 0 0 rgba(56,189,248,0)} }

.chips { display:flex; flex-wrap:wrap; gap:8px; margin:.2rem 0 1rem; }
.chip { padding:6px 12px; border-radius:999px; border:1px solid var(--line); background:var(--card); font-size:.85rem; }
.chip b { font-weight:700; }
.status { display:inline-block; padding:4px 12px; border-radius:999px; font-size:.82rem; font-weight:700; }
.status.run { background:rgba(56,189,248,.15); color:#7dd3fc; } .status.done { background:rgba(34,197,94,.15); color:#86efac; }
.status.fail { background:rgba(239,68,68,.15); color:#fca5a5; }
.vlabel { font-weight:700; margin-bottom:.3rem; } .vlabel span { opacity:.6; font-weight:500; font-size:.85rem; }
.scene-cap { font-size:.8rem; line-height:1.45; margin-top:-.3rem; }
.scene-cap .n { font-weight:800; opacity:.9; } .scene-cap .m { opacity:.75; }
.tag { display:inline-block; padding:1px 7px; border-radius:6px; background:rgba(139,92,246,.18); margin:2px 3px 0 0;
       font-size:.74rem; }
section[data-testid="stSidebar"] { background:linear-gradient(180deg,#11121a,#0d0e14); border-right:1px solid var(--line); }
.side-brand { font-weight:800; font-size:1.2rem; margin:.2rem 0 .6rem; }
.side-brand span { background:linear-gradient(90deg,#c4b5fd,#f9a8d4); -webkit-background-clip:text; color:transparent; }
</style>
"""
st.markdown(CSS, unsafe_allow_html=True)


# ------------------------------------------------------------------ helpers

def jobs() -> list[Path]:
    JOBS.mkdir(exist_ok=True)
    return sorted([p for p in JOBS.iterdir() if (p / "job.json").exists()], key=lambda p: p.stat().st_mtime,
                  reverse=True)


def load(job_dir: Path) -> dict:
    for _ in range(3):
        try:
            return json.loads((job_dir / "job.json").read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001 - file being rewritten
            time.sleep(0.2)
    return {}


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
    out = subprocess.run(["tasklist", "/FI", f"PID eq {pid}", "/NH"], capture_output=True, text=True,
                         creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)).stdout
    return str(pid) in out


def safe_name(name: str) -> str:
    return re.sub(r"[^\w\-]+", "-", name.strip()).strip("-")[:40] or "video"


def mmss(sec: float) -> str:
    sec = max(0, int(sec))
    return f"{sec // 60}:{sec % 60:02d}"


def start_job(name, audio, script, images, lang_label, ai, style, tts: dict | None = None) -> Path:
    lang, model = LANGS[lang_label]
    job_dir = JOBS / f"{time.strftime('%Y%m%d-%H%M%S')}_{safe_name(name)}"
    (job_dir / "inputs" / "images").mkdir(parents=True)
    if tts:  # the runner creates this file from the script first
        a = job_dir / "inputs" / "voice.mp3"
        _vid, lang, model, lang_label = TTS.VOICES[tts["label"]]
    else:
        a = job_dir / "inputs" / audio_filename(audio.name)
        a.write_bytes(audio.getbuffer())
    s = job_dir / "inputs" / Path(script.name).name
    s.write_bytes(script.getbuffer())
    for f in images:
        (job_dir / "inputs" / "images" / Path(f.name).name).write_bytes(f.getbuffer())
    job = {"name": name or a.stem, "audio": str(a), "script": str(s), "images": str(job_dir / "inputs" / "images"),
           "language": lang, "model": model, "language_label": lang_label, "ai": ai, "style": style,
           "status": "starting", "created": time.time(), "n_images": len(images), "tts": tts}
    (job_dir / "job.json").write_text(json.dumps(job, indent=1), encoding="utf-8")
    launch(job_dir)
    return job_dir


def launch(job_dir: Path, *mode: str) -> None:
    """Start the background runner, detached: it keeps working when the browser or app closes."""
    flags = 0
    if os.name == "nt":
        flags = subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.CREATE_NO_WINDOW
    subprocess.Popen([str(PY), str(ROOT / "studio" / "runner.py"), str(job_dir), *mode], cwd=str(ROOT),
                     creationflags=flags, close_fds=True, stdin=subprocess.DEVNULL,
                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def remake_job(job_dir: Path, style: str) -> None:
    path = job_dir / "job.json"
    job = json.loads(path.read_text(encoding="utf-8"))
    job.update(style=style, status="starting", ai=True)
    path.write_text(json.dumps(job, indent=1), encoding="utf-8")
    launch(job_dir, "remake")


def model_events(enh_log: str) -> list[str]:
    out = []
    for line in enh_log.splitlines():
        m = re.search(r"WARNING (\S+?): (.+?) - trying the next model", line)
        if m:
            out.append(f"⚠️ <b>{html.escape(m[1])}</b> — {html.escape(m[2])}, trying the next one")
            continue
        m = re.search(r"WARNING model (\S+) failed", line)
        if m:
            out.append(f"⚠️ <b>{html.escape(m[1])}</b> — not available, trying the next one")
            continue
        m = re.search(r"model (\S+) answered in ([\d.]+)s", line)
        if m:
            out.append(f"✅ <b>{html.escape(m[1])}</b> answered ({float(m[2]):.0f}s)")
        if "AI director unavailable" in line:
            out.append("ℹ️ No AI reachable for some scenes — rules decided them")
    return out


def _clock(line_text: str, pattern: str) -> float | None:
    """Seconds-of-day of the first log line matching pattern (enhancer log has HH:MM:SS)."""
    m = re.search(r"(\d\d):(\d\d):(\d\d) [^\n]*" + pattern, line_text)
    return int(m[1]) * 3600 + int(m[2]) * 60 + int(m[3]) if m else None


def render_eta(enh_log: str) -> str:
    start = _clock(enh_log, r"3/3 rendering")
    marks = re.findall(r"(\d\d):(\d\d):(\d\d) INFO\s+(\d{1,3})%", enh_log)
    if start is None or not marks:
        return ""
    h, m_, s_, pct = marks[-1]
    now = int(h) * 3600 + int(m_) * 60 + int(s_)
    pct = int(pct)
    if pct < 5:
        return "estimating time…"
    left = (now - start) / pct * (100 - pct)
    return f"about {mmss(left)} min left"


def tts_state(job: dict) -> dict:
    """What the voice-over maker is doing (studio/voice.py writes it)."""
    if not job.get("tts"):
        return {}
    return TTS.read_json(Path(job["audio"]).parent / "_tts" / "state.json", {})


def resume_job(job_dir: Path) -> None:
    path = job_dir / "job.json"
    job = json.loads(path.read_text(encoding="utf-8"))
    job.update(status="starting", error=None)
    path.write_text(json.dumps(job, indent=1), encoding="utf-8")
    launch(job_dir)


def answer_part(job: dict, index: int, action: str, text: str = "") -> None:
    """The user's answer for a voice part that failed: the background maker picks it up within seconds."""
    f = Path(job["audio"]).parent / "_tts" / "answers.json"
    answers = TTS.read_json(f, [])
    answers.append({"id": f"{time.time():.3f}-{index}", "index": index, "action": action, "text": text})
    TTS.write_json(f, answers)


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
    ai = job.get("ai", True)

    tr = last_pct(ss_log, "Transcribing")
    rd = last_pct(ss_log, "Rendering MP4")
    er = re.findall(r"INFO\s+(\d{1,3})%", enh_log)
    er = int(er[-1]) if er else None
    loading = "Loading Whisper model" in ss_log
    made = mp4.exists() and (ready or (not ai and job.get("status") == "done"))

    tts = job.get("tts")
    s = [{"i": "📥", "t": "Files received",
          "d": f"{'script' if tts else 'voice · script'} · {job.get('n_images', '?')} images", "state": "done"}]
    ts = tts_state(job)
    voice_ready = (not tts) or (ts.get("state") == "done" and audio.exists())
    if tts:
        d = tts["label"]
        if ts.get("state") == "waiting_internet":
            d = f"📡 No internet — waiting, it will continue by itself from part {ts.get('part')}"
        elif ts.get("state") == "needs_you":
            d = f"🙋 {len(ts.get('issues', []))} part(s) need your answer — see the left panel. The rest is done."
        elif ts.get("state") == "joining":
            d = "joining all parts into one voice-over…"
        elif ts.get("issues"):
            d = f"{tts['label']} · {len(ts['issues'])} part(s) had a problem, continuing with the rest"
        elif ts.get("total") and not voice_ready:
            d = f"{tts['label']} · part {ts.get('done', 0)}/{ts['total']}"
        s.append({"i": "🎙️", "t": "Creating the voice-over", "d": d,
                  "state": "done" if voice_ready else ("now" if ts or job.get("status") == "running" else "wait"),
                  "pct": int(ts.get("done", 0) * 100 / ts["total"]) if ts.get("total") and not voice_ready
                  else None})
    s += [
        {"i": "👂", "t": "Listening to the voice-over",
         "d": "speech → text with word timings" + (" · loading speech model…" if loading and tr is None else ""),
         "state": "done" if has_words else ("now" if voice_ready else "wait"),
         "pct": None if has_words else tr},
        {"i": "🧩", "t": "Matching script parts to the voice", "d": "every image gets its exact start time",
         "state": "done" if has_timeline else ("now" if has_words else "wait")},
        {"i": "🎞️", "t": "Making the original video", "d": f"ScriptSync, unchanged · {mp4.name}",
         "state": "done" if made else ("now" if has_timeline else "wait"),
         "pct": rd if has_timeline and not made else None},
    ]
    if ai:
        style = STYLE_CARDS.get(job.get("style", "subtle"), STYLE_CARDS["subtle"])[1]
        s += [
            {"i": "👁️", "t": "AI waits for the finished video", "d": "only watches — changes nothing",
             "state": "done" if ready else ("now" if (job_dir / "enhancer.log").exists() else "wait")},
            {"i": "🧠", "t": "AI studies every scene & plans the edit",
             "d": f"{style} style · camera moves, transitions, emphasis",
             "state": "done" if rendering else ("now" if planning or ready else "wait"),
             "events": model_events(enh_log)},
            {"i": "✨", "t": "Rendering the AI-enhanced video", "d": render_eta(enh_log) if rendering and not finished
             else f"{audio.stem}_enhanced.mp4",
             "state": "done" if finished else ("now" if rendering else "wait"),
             "pct": er if rendering and not finished else None},
        ]
    s.append({"i": "🏁", "t": "Ready to watch", "d": "", "state": "done" if job.get("status") == "done" else "wait"})
    if failed:
        for x in s:
            if x["state"] == "now":
                x["state"], x["d"] = "fail", job.get("error", "stopped")
                break
    return s


def timeline_html(steps: list[dict]) -> str:
    icon = {"done": "✓", "fail": "✕"}
    rows = []
    for x in steps:
        dot = icon.get(x["state"], x["i"])
        extra = ""
        if x["state"] == "now" and x.get("pct") is not None:
            extra += f"<div class='bar'><i style='width:{min(100, x['pct'])}%'></i></div>" \
                     f"<div class='d'>{x['pct']}%</div>"
        if x.get("events") and x["state"] != "wait":
            extra += "<div class='ev'>" + "<br>".join(x["events"][-6:]) + "</div>"
        rows.append(f"<div class='row {x['state']}'><div class='dot'>{dot}</div><div>"
                    f"<div class='t'>{x['i']}&nbsp; {x['t']}</div><div class='d'>{html.escape(x.get('d', ''))}</div>"
                    f"{extra}</div></div>")
    return "<div class='tl'>" + "".join(rows) + "</div>"


# a job can be opened by link: http://localhost:8504/?job=<folder name>
_q = st.query_params.get("job")
if _q and (JOBS / _q / "job.json").exists() and st.session_state.get("_opened_q") != _q:
    st.session_state["job"] = str(JOBS / _q)
    st.session_state["_opened_q"] = _q

# ------------------------------------------------------------------ sidebar

with st.sidebar:
    st.markdown("<div class='side-brand'>🎬 <span>ScriptSync Studio</span></div>", unsafe_allow_html=True)
    if st.button("＋  New video", width="stretch", type="primary"):
        st.session_state.pop("job", None)
        st.rerun()
    st.caption("YOUR VIDEOS")
    for jd in jobs()[:40]:
        j = load(jd)
        icon = {"done": "✅", "failed": "❌"}.get(j.get("status"), "⏳")
        if icon == "⏳" and tts_state(j).get("state") == "needs_you":
            icon = "🙋"
        when = datetime.fromtimestamp(j.get("created", jd.stat().st_mtime)).strftime("%d %b %H:%M")
        if st.button(f"{icon}  {j.get('name', jd.name)}  ·  {when}", key=f"j_{jd.name}", width="stretch"):
            st.session_state["job"] = str(jd)
            st.session_state["mode"] = ""
            st.rerun()
    _open = Path(st.session_state["job"]) if st.session_state.get("job") else None
    _ts = tts_state(load(_open)) if _open and (_open / "job.json").exists() else {}
    if _ts.get("issues"):
        st.divider()
        st.markdown("### 🙋 Needs your help")
        st.caption("These voice parts did not work. Everything else keeps going. Pick what to do for each:")
        _job = load(_open)
        for it in _ts["issues"]:
            i = it["index"]
            with st.container(border=True):
                st.markdown(f"**Part {i}**")
                st.caption(f"Problem: {it.get('error', '')[:160]}")
                new = st.text_area("Text", it.get("text", ""), key=f"fix_{i}_{it.get('at')}", height=110)
                b1, b2 = st.columns(2)
                if b1.button("🔁 Try again", key=f"retry_{i}_{it.get('at')}", width="stretch", type="primary",
                             help="Uses the text above (you can change it, e.g. remove odd symbols)"):
                    answer_part(_job, i, "retry", new if new.strip() != it.get("text", "").strip() else "")
                    st.toast(f"Part {i}: trying again…")
                if b2.button("⏭️ Skip", key=f"skip_{i}_{it.get('at')}", width="stretch",
                             help="A short silence instead — that picture will show only briefly"):
                    answer_part(_job, i, "skip")
                    st.toast(f"Part {i}: skipped")
    st.divider()
    st.caption("Videos are made in the background — close this tab any time and come back later.")


# ------------------------------------------------------------------ new video page

if "job" not in st.session_state:
    st.markdown("<div class='hero'><div class='film'>🎞️</div><h1>Turn your script + pictures into a "
                "finished video</h1><p>Add your voice-over (or let the app make one), the script and the pictures, "
                "press Start. The video is made automatically, then AI "
                "adds camera moves, transitions and emphasis — and you get both versions to compare.</p></div>",
                unsafe_allow_html=True)

    def head(n, title, sub):
        st.markdown(f"<div class='card-h'><div class='badge'>{n}</div><div><div class='t'>{title}</div>"
                    f"<div class='s'>{sub}</div></div></div>", unsafe_allow_html=True)

    c1, c2, c3 = st.columns(3, gap="medium")
    tts = None
    with c1, st.container(border=True):
        head(1, "Voice-over", "upload yours — or let the app make it")
        vmode = st.segmented_control("Voice source", ["⬆️ Upload mine", "🎙️ Make it for me"],
                                     default="⬆️ Upload mine", label_visibility="collapsed")
        audio = None
        if vmode == "🎙️ Make it for me":
            vlabel = st.selectbox("Voice", list(TTS.VOICES), index=0)
            k1, k2 = st.columns(2)
            rate = k1.slider("Speed", -30, 40, 0, 5, format="%d%%", help="0 = normal. +10 = a bit faster")
            pitch = k2.slider("Pitch", -20, 20, 0, 2, format="%d Hz", help="lower = deeper voice")
            tts = {"label": vlabel, "voice": TTS.VOICES[vlabel][0], "rate": rate, "pitch": pitch}
            st.markdown("<div class='hint'>Free Microsoft neural voice — reads your script part by part. "
                        "Needs internet.</div>", unsafe_allow_html=True)
            if st.button("▶ Hear a sample", width="stretch"):
                sample = SAMPLES.get(TTS.VOICES[vlabel][1], SAMPLES["en"])
                if st.session_state.get("_script_bytes"):
                    tmp = Path(tempfile.gettempdir()) / "preview_script.docx"
                    tmp.write_bytes(st.session_state["_script_bytes"])
                    try:
                        sample = TTS.script_parts(tmp)[0][:400]
                    except Exception:  # noqa: BLE001
                        pass
                with st.spinner("Making a sample…"):
                    try:
                        st.session_state["_sample"] = TTS.say(sample, tts["voice"], rate, pitch).read_bytes()
                    except Exception as exc:  # noqa: BLE001
                        st.error(f"Could not reach the voice service: {exc}")
            if st.session_state.get("_sample"):
                st.audio(st.session_state["_sample"], format="audio/mp3")
        else:
            audio = st.file_uploader("Voice-over", type=AUDIO_TYPES, label_visibility="collapsed")
            if audio:
                st.audio(audio)
    with c2, st.container(border=True):
        head(2, "Script", ".docx with numbered parts")
        script = st.file_uploader("Script", type=["docx"], label_visibility="collapsed")
        st.session_state["_script_bytes"] = bytes(script.getbuffer()) if script else None
        st.markdown("<div class='hint'>Parts numbered 1, 2, 3 … — one part per picture.</div>",
                    unsafe_allow_html=True)
        if script:
            st.markdown(f"<div class='okline'>✓ {html.escape(script.name)}</div>", unsafe_allow_html=True)
    with c3, st.container(border=True):
        head(3, "Pictures", "named 1.png, 2.png, 3.png …")
        images = st.file_uploader("Pictures", type=IMAGE_TYPES, accept_multiple_files=True,
                                  label_visibility="collapsed")
        if images:
            st.markdown(f"<div class='okline'>✓ {len(images)} pictures</div>", unsafe_allow_html=True)
            thumbs = sorted(images, key=lambda f: [int(x) if x.isdigit() else x
                                                    for x in re.split(r"(\d+)", f.name)])[:8]
            cols = st.columns(4)
            for k, f in enumerate(thumbs):
                cols[k % 4].image(f, width="stretch")

    with st.container(border=True):
        head(4, "Edit style", "how strong the AI edit should be")
        style = st.radio("Edit style", list(STYLE_CARDS), horizontal=True, label_visibility="collapsed",
                         format_func=lambda k: f"{STYLE_CARDS[k][0]}  {STYLE_CARDS[k][1]}",
                         captions=[STYLE_CARDS[k][2] for k in STYLE_CARDS])
        s1, s2, s3 = st.columns([2, 2, 3])
        default_name = Path(audio_filename(audio.name)).stem if audio else (Path(script.name).stem if script else "")
        name = s1.text_input("Video name", value=default_name, placeholder="my-video")
        if tts:
            lang = TTS.VOICES[tts["label"]][3]
            s2.text_input("Voice language", value=lang, disabled=True)
        else:
            lang = s2.selectbox("Voice language", list(LANGS))
        ai = s3.toggle("Also make an automatic AI version", value=False,
                       help="Optional. You can always edit the video yourself (with AI help) after it is made.")

    missing = [n for n, v in (("voice-over", audio or tts), ("script", script), ("pictures", images)) if not v]
    if missing:
        st.info("Still needed: " + " · ".join(missing))
    if st.button("▶  Start making the video", type="primary", disabled=bool(missing), width="stretch"):
        with st.spinner("Saving your files…"):
            st.session_state["job"] = str(start_job(name, audio, script, images, lang, ai, style, tts))
        st.rerun()
    st.stop()


# ------------------------------------------------------------------ job page

job_dir = Path(st.session_state["job"])
job = load(job_dir)
status = job.get("status", "starting")
if st.session_state.get("mode") == "edit" and st.session_state.get("edit_job") == str(job_dir):
    if st.button("← Back to the video page"):
        st.session_state["mode"] = ""
        st.rerun()
    editor_page(job_dir, job, launch)
    st.stop()
pill = {"done": ("done", "Ready"), "failed": ("fail", "Stopped")}.get(status, ("run", "Working…"))
style_label = STYLE_CARDS.get(job.get("style", "subtle"), STYLE_CARDS["subtle"])
st.markdown(f"<div class='hero'><div class='film'>🎞️</div><h1>{html.escape(job.get('name', job_dir.name))}</h1>"
            f"<p><span class='status {pill[0]}'>{pill[1]}</span>&nbsp; {job.get('language_label', '')} voice · "
            f"{style_label[0]} {style_label[1]} style · AI {'on' if job.get('ai', True) else 'off'}</p></div>",
            unsafe_allow_html=True)


def panel(j: dict, compact: bool = False) -> bool:
    running = j.get("status") in ("starting", "running")
    if running and j.get("runner_pid") and not pid_alive(j["runner_pid"]):
        j["status"], j["error"] = "failed", "The background process stopped unexpectedly (laptop restarted?)"
        running = False
    t0 = j.get("started") or j.get("created", time.time())
    t1 = j.get("finished") or time.time()
    left, right = st.columns([3, 2], gap="large")
    if compact:
        with left, st.expander(f"✅ How it was made · {mmss(t1 - t0)} min", expanded=False):
            st.markdown(timeline_html(steps_for(job_dir, j)), unsafe_allow_html=True)
    else:
        with left, st.container(border=True):
            st.markdown(f"**Progress** &nbsp;<span style='opacity:.6'>· {mmss(t1 - t0)} elapsed</span>",
                        unsafe_allow_html=True)
            st.markdown(timeline_html(steps_for(job_dir, j)), unsafe_allow_html=True)
    with right:
        with st.expander("🔧 Behind the scenes (logs)", expanded=False):
            if j.get("tts"):
                st.markdown("**Voice-over**")
                st.code(read(job_dir / "tts.log")[-2000:] or "(empty)")
            st.markdown("**AI enhancer**")
            st.code(read(job_dir / "enhancer.log")[-3000:] or "(waiting for the video)")
            st.markdown("**ScriptSync**")
            st.code(read(job_dir / "scriptsync.log")[-3000:] or "(empty)")
            st.caption(f"Folder: {job_dir}")
    return running


@st.fragment(run_every=3)
def live() -> None:
    j = load(job_dir)
    ts = tts_state(j)
    sig = f"{ts.get('state')}|{[x['index'] for x in ts.get('issues', [])]}"
    changed = st.session_state.get("_tts_sig", sig) != sig
    st.session_state["_tts_sig"] = sig
    if ts.get("state") == "waiting_internet":
        st.info("📡 Internet is off. Nothing is lost — it continues by itself from where it stopped.")
    elif ts.get("issues"):
        st.warning(f"🙋 {len(ts['issues'])} voice part(s) need your answer — see **Needs your help** on the left. "
                   "All other parts keep going.")
    if not panel(j) or changed:
        st.rerun(scope="app")   # finished (or the side panel must change): redraw the whole page


if status in ("starting", "running") and (not job.get("runner_pid") or pid_alive(job["runner_pid"])):
    live()
    st.stop()

out = job_dir / "output"
stem = Path(job["audio"]).stem
orig, enh = out / f"{stem}.mp4", out / "enhanced" / f"{stem}_enhanced.mp4"
plan_path = out / "enhanced" / "plan.json"
if status == "failed":
    st.error(job.get("error") or "Something went wrong — open the logs below.")
    f1, f2 = st.columns([1, 2])
    if f1.button("▶️  Resume from where it stopped", type="primary", width="stretch"):
        resume_job(job_dir)
        st.rerun()
    f2.markdown("<div class='hint' style='margin-top:.55rem'>Finished work is kept (e.g. voice parts already made) "
                "— it only does what is left.</div>", unsafe_allow_html=True)
if job.get("warning"):
    st.warning(job["warning"])

if orig.exists() and status != "running":
    e1, e2 = st.columns([1, 2])
    if e1.button("✂️  Edit video", type="primary", width="stretch"):
        st.session_state["mode"] = "edit"
        st.session_state["edit_job"] = str(job_dir)
        st.rerun()
    e2.markdown("<div class='hint' style='margin-top:.55rem'>Open the editor: timeline, zoom, transitions, effects, "
                "AI suggestions and AI instructions (text or voice). The original stays safe.</div>",
                unsafe_allow_html=True)

st.markdown("### 🎬 Before / After")
v1, v2 = st.columns(2, gap="medium")
with v1, st.container(border=True):
    st.markdown("<div class='vlabel'>Original <span>· ScriptSync</span></div>", unsafe_allow_html=True)
    if orig.exists():
        st.video(str(orig))
    if st.button("📂 Open folder", key="o1", width="stretch"):
        os.startfile(str(out))  # noqa: S606 - local app
with v2, st.container(border=True):
    st.markdown("<div class='vlabel'>AI enhanced <span>· " + style_label[1] + "</span></div>", unsafe_allow_html=True)
    if enh.exists():
        st.video(str(enh))
        if st.button("📂 Open folder", key="o2", width="stretch"):
            os.startfile(str(enh.parent))  # noqa: S606
    else:
        st.caption("No AI version for this video.")

if orig.exists():
    with st.container(border=True):
        st.markdown("<div class='card-h'><div class='badge'>🔁</div><div><div class='t'>Try another style</div>"
                    "<div class='s'>Re-makes only the AI version (a few minutes) — the original stays as it is"
                    "</div></div></div>", unsafe_allow_html=True)
        r1, r2 = st.columns([4, 1])
        current = job.get("style", "subtle")
        new_style = r1.radio("Style", list(STYLE_CARDS), horizontal=True, label_visibility="collapsed",
                             index=list(STYLE_CARDS).index(current) if current in STYLE_CARDS else 0,
                             format_func=lambda k: f"{STYLE_CARDS[k][0]}  {STYLE_CARDS[k][1]}", key="restyle")
        if r2.button("🔁 Re-make AI version", type="primary", width="stretch"):
            remake_job(job_dir, new_style)
            st.rerun()

panel(job, compact=status == "done")

if plan_path.exists():
    data = json.loads(plan_path.read_text(encoding="utf-8"))
    plan, scenes, ai_info = data["plan"], data["scenes"], data.get("ai", {})
    models = ", ".join(ai_info.get("models_used", [])) or "rules (no AI reachable)"
    n_punch = sum(1 for p in plan if p.get("punch_times"))
    n_special = sum(1 for p in plan if p.get("transition_in") not in ("cut",))
    dur = scenes[-1]["end"] if scenes else 0
    st.markdown("### 🧠 What the AI decided")
    st.markdown(f"<div class='chips'><div class='chip'>🎞️ <b>{len(plan)}</b> scenes</div>"
                f"<div class='chip'>⏱ <b>{mmss(dur)}</b></div>"
                f"<div class='chip'>🔀 <b>{n_special}</b> soft transitions</div>"
                f"<div class='chip'>🎯 <b>{n_punch}</b> emphasis zooms</div>"
                f"<div class='chip'>🤖 decided by <b>{html.escape(models)}</b></div></div>", unsafe_allow_html=True)
    stills = out / "enhanced" / "stills"
    per_row = 4
    for r in range(0, len(plan), per_row):
        cols = st.columns(per_row, gap="small")
        for k, (p, s) in enumerate(zip(plan[r:r + per_row], scenes[r:r + per_row])):
            with cols[k], st.container(border=True):
                img = stills / f"scene_{s['index']:03d}.jpg"
                if img.exists():
                    st.image(str(img), width="stretch")
                tags = [MOTION_ICON.get(p["motion"], p["motion"])]
                if p.get("transition_in") and p["transition_in"] != "cut":
                    tags.append("🔀 " + p["transition_in"].replace("_", " "))
                if p.get("punch_times"):
                    tags.append("🎯 “" + html.escape(", ".join(p.get("punch_words", []))) + "”")
                if p.get("shake"):
                    tags.append("〰️ shake")
                mood = html.escape(p.get("mood", ""))
                st.markdown(f"<div class='scene-cap'><span class='n'>#{s['index']}</span> "
                            f"<span class='m'>{mmss(s['start'])}–{mmss(s['end'])} · {mood}</span><br>"
                            + "".join(f"<span class='tag'>{t}</span>" for t in tags) + "</div>",
                            unsafe_allow_html=True)
