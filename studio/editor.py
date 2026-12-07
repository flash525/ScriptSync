"""CapCut-style editor page for a finished ScriptSync video.

Manual editing, AI recommendations (accept / reject / customise) and AI instructions by text or
voice all change ONE edit document (with undo / redo). The original video is never changed;
exports are new files you can compare with the original.
"""

from __future__ import annotations

import html
import io
import json
import os
import re
import sys
import tempfile
import time
from pathlib import Path

import streamlit as st
from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from enhancer import editdoc as ED  # noqa: E402
from enhancer import sounds as SND  # noqa: E402

FX_DIR = ROOT / "studio" / "assets" / "fx"

ENV_FILES = [Path(__file__).resolve().parents[1] / ".env", Path(r"E:\flash-ai\.env")]  # optional free AI keys
MOTION_ICON = {"none": "▫️", "zoom_in": "🔍", "zoom_out": "🔭", "pan_left": "⬅️", "pan_right": "➡️", "pan_up": "⬆️",
               "pan_down": "⬇️", "push_in_fast": "💥", "drift": "🌫️"}
TRANS_ICON = {"cut": "", "crossfade": "◐", "dip_black": "●", "flash": "✦", "slide_left": "⇠", "slide_right": "⇢",
              "wipe": "▤", "zoom_through": "◎", "whip": "≋", "circle": "◯"}
EXAMPLES = ["Scene 3 par slow zoom in karo", "Sab scenes par 0.5 second crossfade lagao",
            "Har transition par whoosh sound lagao", "Scene 4 par VHS effect aur thori si film grain",
            "Is scene mein right side pan karo aur thora tez", "Scene 10 mein 'Nobody' lafz par punch-in",
            "Remove all effects from scene 4"]

CSS = """
<style>
.ed-top { display:flex; align-items:center; gap:12px; margin:-.4rem 0 .6rem; }
.ed-title { font-size:1.45rem; font-weight:800; letter-spacing:-.01em; }
.ed-sub { opacity:.65; font-size:.9rem; }
.tl-scene { border-radius:10px; padding:4px; border:2px solid transparent; }
.tl-sel { border-color:#8b5cf6; background:rgba(139,92,246,.12); }
.tl-cap { font-size:.72rem; line-height:1.25; opacity:.85; text-align:center; white-space:nowrap; overflow:hidden; }
.tl-tr { font-size:.72rem; opacity:.9; }
.sug { border:1px solid rgba(148,163,184,.2); border-radius:12px; padding:10px 12px; margin:6px 0; }
.sug.ok { border-color:rgba(34,197,94,.55); background:rgba(34,197,94,.07); }
.sug.no { opacity:.45; }
.sug .h { font-weight:700; } .sug .w { opacity:.7; font-size:.85rem; }
.chat-u { background:rgba(139,92,246,.15); border-radius:12px; padding:8px 12px; margin:6px 0 2px 30px; }
.chat-a { background:rgba(148,163,184,.10); border-radius:12px; padding:8px 12px; margin:2px 30px 6px 0; }
.ruler { display:flex; height:6px; border-radius:4px; overflow:hidden; margin:2px 0 8px; }
.ruler i { display:block; height:100%; border-right:1px solid #0b0c11; }
.fx-name { font-size:.78rem; text-align:center; margin:-4px 0 2px; opacity:.9; }
.fx-cur { border:1px solid rgba(139,92,246,.6); background:rgba(139,92,246,.10); border-radius:12px;
          padding:8px 12px; margin:4px 0 10px; }
.snd { border:1px solid rgba(148,163,184,.2); border-radius:10px; padding:6px 10px; margin:4px 0; font-size:.88rem; }
</style>
"""


# ------------------------------------------------------------------ helpers

def _load_keys() -> None:
    for env_file in ENV_FILES:
        if not env_file.exists():
            continue
        for line in env_file.read_text(encoding="utf-8").splitlines():
            if "=" in line and not line.lstrip().startswith("#"):
                k, v = line.split("=", 1)
                if k.strip().isupper() and v.strip():
                    os.environ.setdefault(k.strip(), v.strip())


@st.cache_data(show_spinner=False, max_entries=500)
def _thumb(path: str, mtime: float, w: int = 320) -> bytes:
    with Image.open(path) as im:
        im = im.convert("RGB")
        im.thumbnail((w, w))
        buf = io.BytesIO()
        im.save(buf, format="JPEG", quality=82)
    return buf.getvalue()


def thumb(sc: dict, w: int = 320):
    p = sc.get("image_path")
    if p and Path(p).exists():
        return _thumb(p, Path(p).stat().st_mtime, w)
    return None


def focus_image(sc: dict, fx: float, fy: float, amount: float, motion: str) -> bytes | None:
    raw = thumb(sc, 520)
    if raw is None:
        return None
    im = Image.open(io.BytesIO(raw)).convert("RGB")
    d = ImageDraw.Draw(im, "RGBA")
    W, H = im.size
    x, y = fx * W, fy * H
    if motion != "none":  # show the final framing of a zoom toward the focus point
        z = 1 + max(amount, 0.0)
        vw, vh = W / z, H / z
        x0 = min(W - vw, max(0, x - vw / 2))
        y0 = min(H - vh, max(0, y - vh / 2))
        d.rectangle([x0, y0, x0 + vw, y0 + vh], outline=(139, 92, 246, 255), width=3)
    d.ellipse([x - 9, y - 9, x + 9, y + 9], outline=(255, 255, 255, 255), width=3)
    d.line([x - 16, y, x + 16, y], fill=(236, 72, 153, 255), width=2)
    d.line([x, y - 16, x, y + 16], fill=(236, 72, 153, 255), width=2)
    buf = io.BytesIO()
    im.save(buf, format="JPEG", quality=85)
    return buf.getvalue()


def task_state(out: Path) -> dict:
    p = out / "edits" / "task.json"
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return {}


def task_pct(out: Path) -> int | None:
    try:
        found = re.findall(r"INFO\s+(\d{1,3})%", (out / "edits" / "task.log").read_text(encoding="utf-8"))
        return int(found[-1]) if found else None
    except FileNotFoundError:
        return None


def mmss(sec: float) -> str:
    sec = max(0, int(sec))
    return f"{sec // 60}:{sec % 60:02d}"


def transcribe(audio_bytes: bytes) -> str:
    """Voice instruction → text. Groq Whisper (free key) first, local Whisper as fallback."""
    _load_keys()
    key = os.environ.get("GROQ_API_KEY", "")
    if key:
        try:
            import requests
            r = requests.post("https://api.groq.com/openai/v1/audio/transcriptions",
                              headers={"Authorization": f"Bearer {key}"},
                              files={"file": ("voice.wav", audio_bytes, "audio/wav")},
                              data={"model": "whisper-large-v3-turbo"}, timeout=60)
            if r.ok and r.json().get("text", "").strip():
                return r.json()["text"].strip()
        except Exception:  # noqa: BLE001
            pass
    from faster_whisper import WhisperModel
    tmp = Path(tempfile.gettempdir()) / "voice_instruction.wav"
    tmp.write_bytes(audio_bytes)
    model = WhisperModel("small.en", device="cpu", compute_type="int8")
    segs, _ = model.transcribe(str(tmp))
    return " ".join(s.text.strip() for s in segs).strip()


def ask_ai(doc: dict, instruction: str, selected: int | None) -> tuple[dict, str]:
    _load_keys()
    from enhancer.router import Router
    router = Router()
    n = len(doc["scenes"])
    result, model = router.ask(lambda m: ED.instruction_messages(doc, instruction, selected),
                               lambda t: ED.parse_instruction(t, n), vision_first=True, max_tokens=1500,
                               temperature=0.2)
    return result, model.name


# ------------------------------------------------------------------ page

def editor_page(job_dir: Path, job: dict, launch) -> None:
    st.markdown(CSS, unsafe_allow_html=True)
    out = job_dir / "output"
    store = ED.EditStore(out)
    doc = store.doc()
    scenes = doc["scenes"]
    labels, pos = store.history_labels()
    rev = f"{pos}-{len(labels)}"
    ss = st.session_state
    sel = int(ss.get("ed_sel", 1))
    sel = max(1, min(len(scenes), sel))
    sc = scenes[sel - 1]
    previews = out / "edits" / "previews"
    renders = out / "edits" / "renders"
    task = task_state(out)
    busy = task.get("status") == "running"

    # ---------------- top bar
    t1, t2, t3, t4, t5, t6 = st.columns([3.2, 0.8, 0.8, 1.3, 1.6, 1.5])
    t1.markdown(f"<div class='ed-title'>✂️ {html.escape(job.get('name', ''))}</div>"
                f"<div class='ed-sub'>{len(scenes)} scenes · {mmss(doc['duration'])} · original stays untouched"
                f"</div>", unsafe_allow_html=True)
    if t2.button("↶", help=f"Undo: {labels[pos] if pos > 0 else 'nothing'}", disabled=pos == 0, width="stretch"):
        st.toast(f"Undone: {store.undo()}")
        st.rerun()
    if t3.button("↷", help="Redo", disabled=pos >= len(labels) - 1, width="stretch"):
        st.toast(f"Redone: {store.redo()}")
        st.rerun()
    with t4.popover("🕘 History", width="stretch"):
        for k, lab in enumerate(labels):
            st.markdown(("**➜ " if k == pos else "&nbsp;&nbsp;&nbsp;") + html.escape(lab) + ("**" if k == pos else ""),
                        unsafe_allow_html=True)
    if t5.button("▶ Preview whole video", disabled=busy, width="stretch",
                 help="Fast, lower quality (960×540) — runs in the background"):
        launch(job_dir, "edit", "preview")
        st.rerun()
    if t6.button("⬇ Export", type="primary", disabled=busy, width="stretch",
                 help="Full quality final video — a new file; the original is not changed"):
        launch(job_dir, "edit", "export")
        st.rerun()

    _task_bar(out, task)

    # ---------------- main area
    left, right = st.columns([1.4, 1.1], gap="large")
    with left:
        _preview_box(out, doc, sc, previews, renders)
        _timeline(scenes, sel, doc.get("sounds", []))
    with right:
        tab_m, tab_tr, tab_fx, tab_snd, tab_s, tab_t = st.tabs(
            ["🎥 Camera", "🔀 Transitions", "✨ Effects", "🔊 Sounds", "💡 AI", "💬 Tell AI"])
        with tab_m:
            _inspector(store, doc, sc, rev, previews, out)
        with tab_tr:
            _transitions_tab(store, doc, sc, rev)
        with tab_fx:
            _effects_tab(store, doc, sc, rev)
        with tab_snd:
            _sounds_tab(store, doc, sc, rev)
        with tab_s:
            _suggestions(store, doc, out, job_dir, launch, busy, task)
        with tab_t:
            _instructions(store, doc, sel)

    _compare(out, job, renders)


def _task_bar(out: Path, task: dict) -> None:
    if not task:
        return
    names = {"recommend": "AI is studying the video for suggestions", "preview": "Making a quick preview of the "
             "whole video", "export": "Exporting the final video (full quality)"}
    if task.get("status") == "running":
        @st.fragment(run_every=3)
        def poll():
            t = task_state(out)
            if t.get("status") != "running":
                st.rerun(scope="app")
            pct = task_pct(out)
            el = time.time() - t.get("started", time.time())
            st.progress((pct or 0) / 100, text=f"⏳ {names.get(t.get('kind'), 'Working')} … "
                                               f"{pct if pct is not None else ''}{'%' if pct is not None else ''} · "
                                               f"{mmss(el)} — you can keep editing")
        poll()
    elif task.get("status") == "failed":
        st.error(f"{names.get(task.get('kind'), 'Task')} failed: {task.get('error', '')}")


def _preview_box(out: Path, doc: dict, sc: dict, previews: Path, renders: Path) -> None:
    with st.container(border=True):
        view = st.segmented_control("Preview", ["This scene", "Whole video (preview)", "Original"],
                                    default="This scene", label_visibility="collapsed", key="ed_view")
        if view == "Whole video (preview)":
            f = renders / "preview_full.mp4"
            if f.exists():
                st.video(str(f))
                st.caption("Made " + time.strftime("%H:%M", time.localtime(f.stat().st_mtime)) +
                           " — press ▶ Preview whole video again after changes.")
            else:
                st.info("Press **▶ Preview whole video** (top) to make a quick preview of all your edits.")
        elif view == "Original":
            tl = json.loads((out / "timeline.json").read_text(encoding="utf-8"))
            st.video(str(out / f"{Path(tl['audio_path']).stem}.mp4"), start_time=int(sc["start"]))
        else:
            f = previews / f"scene{sc['index']:03d}.mp4"
            key = json.dumps({k: sc[k] for k in ED.EDITABLE}, sort_keys=True) + str(sc["start"]) + \
                json.dumps([doc.get("sounds"), doc.get("music")], sort_keys=True)
            fresh = f.exists() and st.session_state.get(f"pv_{sc['index']}") == key
            if fresh:
                st.video(str(f), autoplay=True)
            else:
                img = thumb(sc, 960)
                if img:
                    st.image(img, width="stretch")
            c1, c2 = st.columns([1, 2])
            if c1.button("▶ Preview scene", type="primary" if not fresh else "secondary", width="stretch",
                         key=f"pvb_{sc['index']}"):
                with st.spinner("Rendering this scene… (a few seconds)"):
                    _render_scene_preview(out, doc, sc, f)
                st.session_state[f"pv_{sc['index']}"] = key
                st.rerun()
            c2.markdown(f"**Scene {sc['index']}** · {mmss(sc['start'])}–{mmss(sc['end'])}  \n"
                        f"<span style='opacity:.7'>{html.escape(ED.describe(sc) or 'no effect (like the original)')}"
                        f"</span>", unsafe_allow_html=True)


def _render_scene_preview(out: Path, doc: dict, sc: dict, dest: Path) -> None:
    lead = sc["transition_seconds"] if sc["transition_in"] != "cut" else 0.0
    a = max(0.0, sc["start"] - lead / 2 - 0.4)
    b = min(doc["duration"], sc["end"] + 0.2)
    ED.render_edit(out, dest, window=(a, b), size=(960, 540), fps=24, workers=1, doc=doc, preset="ultrafast", crf=26)


def _timeline(scenes: list[dict], sel: int, sound_list: list | None = None) -> None:
    sound_list = sound_list or []
    per_page = 12
    pages = (len(scenes) + per_page - 1) // per_page
    page = (sel - 1) // per_page
    if pages > 1:
        page = st.slider("Timeline page", 1, pages, page + 1, key="ed_page", label_visibility="collapsed") - 1
    chunk = scenes[page * per_page:(page + 1) * per_page]
    total = sum(max(0.5, s["end"] - s["start"]) for s in scenes)
    colors = ["#8b5cf6", "#ec4899", "#38bdf8", "#22c55e", "#f59e0b", "#a78bfa"]
    st.markdown("<div class='ruler'>" + "".join(
        f"<i style='width:{100 * max(0.5, s['end'] - s['start']) / total:.2f}%;background:"
        f"{colors[k % len(colors)] if s['index'] != sel else '#ffffff'}'></i>" for k, s in enumerate(scenes)) +
                "</div>", unsafe_allow_html=True)
    per_row = 6
    for r in range(0, len(chunk), per_row):
        cols = st.columns(per_row, gap="small")
        for col, s in zip(cols, chunk[r:r + per_row]):
            with col:
                img = thumb(s, 240)
                if img:
                    st.image(img, width="stretch")
                tr = TRANS_ICON.get(s["transition_in"], "🔀")
                icons = MOTION_ICON.get(s["motion"], "") + (" 🎯" if s["punch_words"] else "") + \
                    (" ✨" if s.get("effects") else "") + (" 🔊" if s.get("transition_sound") or any(
                        x.get("scene") == s["index"] for x in sound_list) else "") +                     (" ✨" if s["entry"] == "pop" else "") + (" 〰️" if s["shake"] > 0 else "")
                if st.button(f"{tr} {s['index']}".strip(), key=f"tl_{s['index']}", width="stretch",
                             type="primary" if s["index"] == sel else "secondary",
                             help=f"{mmss(s['start'])}–{mmss(s['end'])}: {s['text'][:120]}"):
                    st.session_state["ed_sel"] = s["index"]
                    st.rerun()
                st.markdown(f"<div class='tl-cap'>{icons or '▫️'} · {s['end'] - s['start']:.1f}s</div>",
                            unsafe_allow_html=True)
    st.caption("Click a scene to edit it.  🔀 transition · 🔍 zoom in · 🔭 zoom out · 🎯 punch-in · ✨ effects · "
               "🔊 sound")


def _inspector(store: ED.EditStore, doc: dict, sc: dict, rev: str, previews: Path, out: Path) -> None:
    k = f"{sc['index']}_{rev}"
    st.markdown(f"**Scene {sc['index']}** · {mmss(sc['start'])}–{mmss(sc['end'])}")
    st.caption(sc["text"][:300])
    with st.form(f"insp_{k}", border=False):
        st.markdown("###### 🎥 Camera")
        m1, m2 = st.columns(2)
        motion = m1.selectbox("Movement", list(ED.MOTIONS), index=list(ED.MOTIONS).index(sc["motion"]),
                              format_func=lambda x: f"{MOTION_ICON[x]} {ED.MOTIONS[x]}", key=f"mo_{k}")
        amount = m2.slider("Strength", 0, 35, int(round(sc["amount"] * 100)), format="%d%%", key=f"am_{k}")
        c1, c2 = st.columns(2)
        curve = c1.selectbox("Speed curve", list(ED.CURVES), index=list(ED.CURVES).index(sc["curve"]),
                             format_func=lambda x: ED.CURVES[x], key=f"cu_{k}")
        portion = c2.slider("Move ends at", 30, 100, int(round(sc["move_portion"] * 100)), 5, format="%d%%",
                            help="100% = moves for the whole scene. Lower = faster move that then holds.",
                            key=f"mp_{k}")
        f1, f2 = st.columns(2)
        fx = f1.slider("Focus ↔", 0, 100, int(round(sc["focus"][0] * 100)), key=f"fx_{k}")
        fy = f2.slider("Focus ↕", 0, 100, int(round(sc["focus"][1] * 100)), key=f"fy_{k}")
        img = focus_image(sc, fx / 100, fy / 100, amount / 100, motion)
        if img:
            st.image(img, caption="✚ focus point · purple box = final framing (updates after ✓ Apply)",
                     width="stretch")

        st.markdown("###### 🎯 Emphasis")
        words = list(dict.fromkeys(w for w, _t in sc.get("words", []) if re.search(r"\w", w)))
        options = list(dict.fromkeys(words + sc["punch_words"]))
        punch_words = st.multiselect("Punch-in zoom on these words", options, default=sc["punch_words"],
                                     key=f"pw_{k}")
        p1, p2 = st.columns(2)
        punch = p1.slider("Punch strength", 0, 20, int(round(sc["punch"] * 100)), format="%d%%", key=f"ps_{k}")
        hold = p2.slider("Punch hold (s)", 0.2, 3.0, float(sc["punch_hold"]), 0.1, key=f"ph_{k}")
        e1, e2 = st.columns(2)
        pop = e1.toggle("Pop-in entry", value=sc["entry"] == "pop", key=f"po_{k}")
        shake = e2.slider("Camera shake", 0, 100, int(round(sc["shake"] * 100)), 5, format="%d%%", key=f"sh_{k}")

        b1, b2 = st.columns(2)
        apply = b1.form_submit_button("✓ Apply", type="primary", width="stretch")
        apply_all = b2.form_submit_button("Apply to all scenes", width="stretch",
                                          help="Copies these camera settings (not focus/punch words) to every scene")
    changes = {"motion": motion, "amount": amount / 100, "curve": curve, "move_portion": portion / 100,
               "focus": [fx / 100, fy / 100],
               "punch_words": punch_words, "punch": punch / 100, "punch_hold": hold,
               "entry": "pop" if pop else "none", "shake": shake / 100}
    if apply:
        ED.set_fields(doc, [sc["index"]], changes)
        store.commit(doc, f"Scene {sc['index']}: {ED.describe(doc['scenes'][sc['index'] - 1]) or 'no effect'}")
        st.toast("Applied — press ▶ Preview scene to see it")
        st.rerun()
    if apply_all:
        common = {k2: v for k2, v in changes.items() if k2 not in ("focus", "punch_words")}
        ED.set_fields(doc, [s["index"] for s in doc["scenes"]], common)
        store.commit(doc, f"All scenes: camera {ED.MOTIONS[motion]}")
        st.toast("Applied to all scenes")
        st.rerun()
    if st.button("↺ Reset this scene (camera, transition, effects, sounds)", width="stretch", key=f"rs_{k}"):
        ED.set_fields(doc, [sc["index"]], {k2: v for k2, v in ED.DEFAULT_SCENE.items() if k2 in ED.EDITABLE})
        doc["sounds"] = [x for x in doc.get("sounds", []) if x.get("scene") != sc["index"]]
        store.commit(doc, f"Scene {sc['index']}: reset")
        st.rerun()


def _suggestions(store, doc, out: Path, job_dir: Path, launch, busy: bool, task: dict) -> None:
    rec_path = out / "edits" / "recommendations.json"
    st.caption("AI watches the finished video and suggests a tasteful edit for every scene. "
               "Accept, reject, or accept and then fine-tune in the Manual tab.")
    if busy and task.get("kind") == "recommend":
        st.info("AI is studying the video… suggestions appear here in 1-3 minutes.")
        return
    if not rec_path.exists():
        if st.button("💡 Get AI suggestions", type="primary", width="stretch", disabled=busy):
            launch(job_dir, "edit", "recommend")
            st.rerun()
        return
    rec = json.loads(rec_path.read_text(encoding="utf-8"))
    items = rec["items"]
    a1, a2, a3 = st.columns(3)
    pending = [it for it in items if it.get("state") not in ("accepted", "rejected")]
    if a1.button(f"✓ Accept all ({len(pending)})", type="primary", width="stretch", disabled=not pending):
        for it in pending:
            ED.set_fields(doc, [it["index"]], it["fields"])
            it["state"] = "accepted"
        store.commit(doc, f"AI suggestions accepted ({len(pending)} scenes)")
        rec_path.write_text(json.dumps(rec, indent=1), encoding="utf-8")
        st.rerun()
    if a2.button("✗ Reject all", width="stretch", disabled=not pending):
        for it in pending:
            it["state"] = "rejected"
        rec_path.write_text(json.dumps(rec, indent=1), encoding="utf-8")
        st.rerun()
    if a3.button("🔄 New suggestions", width="stretch", disabled=busy):
        rec_path.unlink()
        launch(job_dir, "edit", "recommend")
        st.rerun()
    st.caption("By " + (", ".join(rec.get("models", [])) or "rules (no AI reachable)"))
    for it in items:
        state = it.get("state", "")
        cls = {"accepted": "sug ok", "rejected": "sug no"}.get(state, "sug")
        text = ED.describe({**ED.DEFAULT_SCENE, **it["fields"]}) or "keep as it is"
        st.markdown(f"<div class='{cls}'><div class='h'>Scene {it['index']} · {html.escape(text)}</div>"
                    f"<div class='w'>{html.escape(it.get('why', ''))}"
                    f"{' · ✓ accepted' if state == 'accepted' else ' · ✗ rejected' if state == 'rejected' else ''}"
                    f"</div></div>", unsafe_allow_html=True)
        if not state:
            b1, b2, b3 = st.columns(3)
            if b1.button("✓ Accept", key=f"sa_{it['index']}", width="stretch"):
                ED.set_fields(doc, [it["index"]], it["fields"])
                store.commit(doc, f"Scene {it['index']}: AI suggestion")
                it["state"] = "accepted"
                rec_path.write_text(json.dumps(rec, indent=1), encoding="utf-8")
                st.rerun()
            if b2.button("✎ Customise", key=f"sc_{it['index']}", width="stretch",
                         help="Accept it and open this scene in the Manual tab to change it"):
                ED.set_fields(doc, [it["index"]], it["fields"])
                store.commit(doc, f"Scene {it['index']}: AI suggestion (to customise)")
                it["state"] = "accepted"
                rec_path.write_text(json.dumps(rec, indent=1), encoding="utf-8")
                st.session_state["ed_sel"] = it["index"]
                st.toast(f"Scene {it['index']} selected — adjust it in the Manual tab")
                st.rerun()
            if b3.button("✗ Reject", key=f"sr_{it['index']}", width="stretch"):
                it["state"] = "rejected"
                rec_path.write_text(json.dumps(rec, indent=1), encoding="utf-8")
                st.rerun()


def _instructions(store, doc, sel: int) -> None:
    ss = st.session_state
    chat = ss.setdefault("ed_chat", [])
    st.caption("Tell the AI what to change — type or speak (English, Urdu, Roman Urdu, Hindi). "
               f"\"This scene\" means the selected scene ({sel}).")
    for role, msg in chat[-10:]:
        st.markdown(f"<div class='chat-{'u' if role == 'u' else 'a'}'>{html.escape(msg)}</div>",
                    unsafe_allow_html=True)
    with st.form("instr", clear_on_submit=True, border=False):
        text = st.text_area("Instruction", placeholder=EXAMPLES[0] + "\n" + EXAMPLES[1], height=90,
                            label_visibility="collapsed")
        voice = st.audio_input("🎤 Or say it", key=f"voice_{len(chat)}")
        go = st.form_submit_button("✨ Do it", type="primary", width="stretch")
    with st.expander("Examples"):
        for e in EXAMPLES:
            st.markdown(f"- {e}")
    if not go:
        return
    instruction = (text or "").strip()
    if voice is not None and not instruction:
        with st.spinner("Listening…"):
            try:
                instruction = transcribe(voice.getvalue())
            except Exception as exc:  # noqa: BLE001
                st.error(f"Could not understand the recording: {exc}")
                return
    if not instruction:
        st.warning("Type an instruction or record one.")
        return
    chat.append(("u", instruction))
    with st.spinner("AI is editing…"):
        try:
            result, model = ask_ai(doc, instruction, sel)
        except Exception as exc:  # noqa: BLE001
            chat.append(("a", f"Sorry — no AI model answered right now ({exc}). Try again in a minute."))
            st.rerun()
    if result["changes"]:
        touched = []
        for ch in result["changes"]:
            ED.set_fields(doc, ch["scenes"], ch["set"])
            touched += ch["scenes"]
        store.commit(doc, f"AI: {instruction[:60]}")
        scenes_txt = ", ".join(str(x) for x in sorted(set(touched)))
        chat.append(("a", f"{result['reply'] or 'Done.'}  (scenes {scenes_txt} · {model} · undo with ↶)"))
        if len(set(touched)) == 1:
            ss["ed_sel"] = touched[0]
    else:
        chat.append(("a", result["reply"] or "I did not understand — please say which scene and what to do."))
    st.rerun()


def _compare(out: Path, job: dict, renders: Path) -> None:
    # only finished exports (their edit snapshot .json is written after the video is complete)
    exports = sorted([p for p in renders.glob("edited_v*.mp4") if p.with_suffix(".json").exists()],
                     key=lambda p: p.stat().st_mtime, reverse=True)
    if not exports:
        return
    st.markdown("### 🆚 Compare")
    names = [p.name for p in exports]
    pick = st.selectbox("Edited version", names, index=0)
    tl = json.loads((out / "timeline.json").read_text(encoding="utf-8"))
    orig = out / f"{Path(tl['audio_path']).stem}.mp4"
    c1, c2 = st.columns(2, gap="medium")
    with c1, st.container(border=True):
        st.markdown("**Original** · never changed")
        st.video(str(orig))
    with c2, st.container(border=True):
        f = renders / pick
        st.markdown(f"**{pick}** · {time.strftime('%d %b %H:%M', time.localtime(f.stat().st_mtime))}")
        st.video(str(f))
        if st.button("📂 Open exports folder", width="stretch"):
            os.startfile(str(renders))  # noqa: S606


# ------------------------------------------------------------------ transitions / effects / sounds tabs

def _gif(kind: str, key: str) -> None:
    f = FX_DIR / f"{kind}_{key}.gif"
    if f.exists():
        st.image(str(f), width="stretch")


def _gallery(groups: dict, prefix: str, current: list[str], on_pick, key: str, per_row: int = 3,
             button: str = "Use") -> None:
    cat = st.segmented_control("Category", list(groups), default=list(groups)[0], key=f"cat_{key}",
                               label_visibility="collapsed") or list(groups)[0]
    items = list(groups[cat].items())
    for r in range(0, len(items), per_row):
        cols = st.columns(per_row, gap="small")
        for col, (fid, label) in zip(cols, items[r:r + per_row]):
            with col:
                _gif(prefix, fid)
                st.markdown(f"<div class='fx-name'>{html.escape(label)}</div>", unsafe_allow_html=True)
                on = fid in current
                if st.button(("✓ " if on else "") + button, key=f"{key}_{fid}", width="stretch",
                             type="primary" if on else "secondary"):
                    on_pick(fid)


def _sound_label(sid: str) -> str:
    it = SND.by_id(sid) if sid else None
    return f"{it['title']} · {it['duration']:.1f}s" if it else "— none —"


def _transitions_tab(store, doc: dict, sc: dict, rev: str) -> None:
    scenes = doc["scenes"]
    if sc["index"] == 1 and len(scenes) > 1:   # scene 1 has no "arrival": edit the change 1 -> 2
        sc = scenes[1]
    idx = sc["index"]
    k = f"{idx}_{rev}"
    if idx == 1:
        st.info("This video has only one scene — there is no picture change for a transition.")
    else:
        secs = "" if sc["transition_in"] == "cut" else f" · {sc['transition_seconds']:.2f}s"
        snd = f" · 🔊 {html.escape(_sound_label(sc['transition_sound']))}" if sc.get("transition_sound") else ""
        st.markdown(f"<div class='fx-cur'><b>Scene {idx - 1} → {idx}</b> &nbsp;·&nbsp; "
                    f"{html.escape(ED.TRANSITIONS.get(sc['transition_in'], sc['transition_in']))}{secs}{snd}"
                    f"</div>", unsafe_allow_html=True)

        def pick(fid: str) -> None:
            ED.set_fields(doc, [idx], {"transition_in": fid})
            store.commit(doc, f"Scene {idx}: transition {ED.TRANSITIONS[fid]}")
            st.toast(f"{ED.TRANSITIONS[fid]} → scene {idx}. Press ▶ Preview scene to see it.")
            st.rerun()

        _gallery(ED.TRANSITION_GROUPS, "t", [sc["transition_in"]], pick, f"trg_{k}")
        with st.form(f"trf_{k}", border=True):
            st.markdown("###### ⏱ Speed & 🔊 sound")
            tsec = st.slider("Duration (seconds) — shorter = faster", 0.1, 2.0, float(sc["transition_seconds"]),
                             0.05, key=f"tsec_{k}")
            options = [""] + ED.TRANSITION_SOUNDS + [x["id"] for x in SND.in_group("Whoosh & transitions")
                                                     if x["id"] not in ED.TRANSITION_SOUNDS]
            cur = sc.get("transition_sound", "")
            snd = st.selectbox("Sound on this transition", options, index=options.index(cur) if cur in options else 0,
                               format_func=_sound_label, key=f"tsnd_{k}")
            vol = st.slider("Sound volume", 0, 200, int(sc.get("transition_sound_vol", 0.8) * 100), 5,
                            format="%d%%", key=f"tvol_{k}")
            if st.form_submit_button("✓ Save", type="primary", width="stretch"):
                ED.set_fields(doc, [idx], {"transition_seconds": tsec, "transition_sound": snd,
                                           "transition_sound_vol": vol / 100})
                store.commit(doc, f"Scene {idx}: transition {tsec:.2f}s" + (" + sound" if snd else ""))
                st.rerun()
        if sc.get("transition_sound"):
            it = SND.by_id(sc["transition_sound"])
            if it:
                st.audio(it["path"])

    st.markdown("###### 🌐 Every scene change")
    st.caption("Use the same transition at every picture change, or rotate between a few you like.")
    mix = st.multiselect("Transitions to use", list(ED.TRANSITIONS)[1:], default=[sc["transition_in"]]
                         if sc["transition_in"] != "cut" else ["crossfade"],
                         format_func=lambda x: ED.TRANSITIONS[x], key=f"trmix_{k}")
    a1, a2 = st.columns(2)
    dur_all = a1.slider("Duration", 0.1, 2.0, float(sc["transition_seconds"]), 0.05, key=f"trdur_{k}")
    snd_all = a2.selectbox("Sound", [""] + ED.TRANSITION_SOUNDS, format_func=_sound_label, key=f"trsnd_{k}",
                           index=(([""] + ED.TRANSITION_SOUNDS).index(sc.get("transition_sound", ""))
                                  if sc.get("transition_sound", "") in ED.TRANSITION_SOUNDS else 0))
    b1, b2 = st.columns(2)
    if b1.button("🌐 Apply to all scene changes", type="primary", width="stretch", disabled=not mix,
                 key=f"trall_{k}", help="One transition: every change uses it. Several: they take turns."):
        for j, s2 in enumerate(scenes[1:]):
            ED.set_fields(doc, [s2["index"]], {"transition_in": mix[j % len(mix)], "transition_seconds": dur_all,
                                               "transition_sound": snd_all})
        store.commit(doc, "All scene changes: " + ", ".join(ED.TRANSITIONS[m] for m in mix))
        st.toast(f"Applied to {len(scenes) - 1} scene changes")
        st.rerun()
    if b2.button("✂️ Remove all (hard cuts)", width="stretch", key=f"trnone_{k}"):
        ED.set_fields(doc, [s2["index"] for s2 in scenes], {"transition_in": "cut", "transition_sound": ""})
        store.commit(doc, "All transitions removed")
        st.rerun()


def _effects_tab(store, doc: dict, sc: dict, rev: str) -> None:
    idx = sc["index"]
    k = f"{idx}_{rev}"
    dur = round(sc["end"] - sc["start"], 2)
    effects = list(sc.get("effects", []))
    st.markdown(f"**Effects on scene {idx}** · {dur:.1f}s")
    if effects:
        with st.form(f"eff_{k}", border=True):
            new = []
            for n, ef in enumerate(effects):
                c1, c2 = st.columns([3, 1])
                c1.markdown(f"**{html.escape(ED.EFFECTS.get(ef['id'], ef['id']))}**")
                keep = not c2.checkbox("Remove", key=f"efrm_{k}_{n}")
                strength = st.slider("Strength", 5, 100, int(ef["strength"] * 100), 5, format="%d%%",
                                     key=f"efs_{k}_{n}")
                to = ef["to"] if ef.get("to") is not None else dur
                rng = st.slider("When (seconds inside the scene)", 0.0, float(dur), (float(ef["from"]), float(to)),
                                0.1, key=f"eft_{k}_{n}")
                if keep:
                    new.append({"id": ef["id"], "strength": strength / 100, "from": rng[0],
                                "to": None if rng[1] >= dur - 0.01 else rng[1]})
                st.divider()
            if st.form_submit_button("✓ Save effects", type="primary", width="stretch"):
                ED.set_fields(doc, [idx], {"effects": new})
                store.commit(doc, f"Scene {idx}: effects " + (", ".join(ED.EFFECTS[e['id']] for e in new) or "removed"))
                st.rerun()
    else:
        st.caption("No effects yet — add one below (you can stack several).")

    def add(fid: str) -> None:
        if any(e["id"] == fid for e in effects):
            ED.set_fields(doc, [idx], {"effects": [e for e in effects if e["id"] != fid]})
            store.commit(doc, f"Scene {idx}: removed {ED.EFFECTS[fid]}")
        else:
            ED.set_fields(doc, [idx], {"effects": effects + [{"id": fid, "strength": 0.6}]})
            store.commit(doc, f"Scene {idx}: + {ED.EFFECTS[fid]}")
            st.toast(f"{ED.EFFECTS[fid]} added — adjust strength/time above, ▶ Preview scene to see it")
        st.rerun()

    _gallery(ED.EFFECT_GROUPS, "e", [e["id"] for e in effects], add, f"efg_{k}", button="Add")
    st.markdown("###### 🌐 Whole video")
    c1, c2 = st.columns(2)
    if c1.button("Copy these effects to ALL scenes", width="stretch", disabled=not effects, key=f"efall_{k}"):
        ED.set_fields(doc, [s2["index"] for s2 in doc["scenes"]], {"effects": effects})
        store.commit(doc, "All scenes: effects " + ", ".join(ED.EFFECTS[e["id"]] for e in effects))
        st.rerun()
    if c2.button("Remove effects from ALL scenes", width="stretch", key=f"efnone_{k}"):
        ED.set_fields(doc, [s2["index"] for s2 in doc["scenes"]], {"effects": []})
        store.commit(doc, "All effects removed")
        st.rerun()


def _sounds_tab(store, doc: dict, sc: dict, rev: str) -> None:
    idx = sc["index"]
    k = f"{idx}_{rev}"
    n = len(doc["scenes"])
    sounds = doc.get("sounds", [])
    dur = round(sc["end"] - sc["start"], 2)

    # ---- sounds already in this scene
    mine = [(j, x) for j, x in enumerate(sounds) if x.get("scene") == idx]
    st.markdown(f"**Sounds starting in scene {idx}**")
    if not mine:
        st.caption("None yet.")
    for j, x in mine:
        c1, c2 = st.columns([5, 1])
        loop = f" · loops until scene {x['until_scene']}" if x.get("until_scene") else ""
        c1.markdown(f"<div class='snd'>🔊 <b>{html.escape(_sound_label(x['sound']))}</b><br>"
                    f"at +{float(x.get('offset', 0)):.1f}s · volume {int(float(x.get('volume', 0.8)) * 100)}%{loop}"
                    f"</div>", unsafe_allow_html=True)
        if c2.button("✕", key=f"sdel_{k}_{j}", help="Remove this sound"):
            doc["sounds"] = [y for i2, y in enumerate(sounds) if i2 != j]
            store.commit(doc, f"Scene {idx}: sound removed")
            st.rerun()

    # ---- add a sound
    with st.container(border=True):
        st.markdown(f"###### ➕ Add a sound to scene {idx}")
        g1, g2 = st.columns([3, 2])
        group = g1.selectbox("Type", [g for g in SND.GROUPS if g != "Background music"], key=f"sgrp_{k}")
        q = g2.text_input("Search", key=f"sq_{k}", placeholder="e.g. door, rain, boom")
        items = SND.in_group(group, q)
        if not items:
            st.caption("Nothing found.")
        else:
            pick = st.selectbox("Sound", [x["id"] for x in items], format_func=_sound_label, key=f"spick_{k}")
            it = SND.by_id(pick)
            st.audio(it["path"])
            c1, c2 = st.columns(2)
            off = c1.slider("Starts at (s into the scene)", 0.0, float(max(0.1, dur - 0.1)), 0.0, 0.1, key=f"soff_{k}")
            vol = c2.slider("Volume", 0, 200, 60 if group == "Background ambience" else 90, 5, format="%d%%",
                            key=f"svol_{k}")
            until = None
            if group in SND.LOOP_GROUPS or it["duration"] > 4:
                if st.toggle("Keep playing (loop) to a later scene", value=group in SND.LOOP_GROUPS, key=f"slp_{k}"):
                    until = st.number_input("Until the end of scene", idx, n, min(n, idx + 3), key=f"sun_{k}")
            if it.get("credit"):
                st.caption("ℹ️ This one needs a credit in your video description (CC-BY) — it is written to "
                           "credits.txt next to your export.")
            if st.button("➕ Add sound", type="primary", width="stretch", key=f"sadd_{k}"):
                entry = {"sound": pick, "scene": idx, "offset": off, "volume": vol / 100}
                if until:
                    entry["until_scene"] = int(until)
                doc.setdefault("sounds", []).append(entry)
                store.commit(doc, f"Scene {idx}: + sound {it['title']}")
                st.toast("Sound added — ▶ Preview scene to hear it")
                st.rerun()

    # ---- background music for the whole video
    with st.container(border=True):
        st.markdown("###### 🎵 Background music")
        m = doc.get("music") or {}
        tracks = SND.in_group("Background music")
        ids = [x["id"] for x in tracks]
        if not ids:
            st.caption("No music found in the sound library.")
            return
        cur = m.get("sound") if m.get("sound") in ids else ids[0]
        tr = st.selectbox("Track", ids, index=ids.index(cur), format_func=_sound_label, key=f"mtr_{k}")
        st.audio(SND.by_id(tr)["path"])
        c1, c2 = st.columns(2)
        mv = c1.slider("Music volume (under the voice)", 0, 60, int(float(m.get("volume", 0.15)) * 100), 1,
                       format="%d%%", key=f"mvol_{k}")
        rng = c2.slider("From scene → to scene", 1, max(2, n), (int(m.get("from_scene", 1)),
                                                                int(min(n, m.get("to_scene", n)))), key=f"mrng_{k}")
        st.caption("Music by Kevin MacLeod (incompetech.com) needs a credit — it goes into credits.txt.")
        b1, b2 = st.columns(2)
        if b1.button("🎵 Set music" if not m else "🎵 Update music", type="primary", width="stretch", key=f"mset_{k}"):
            doc["music"] = {"sound": tr, "volume": mv / 100, "from_scene": rng[0], "to_scene": min(n, rng[1])}
            store.commit(doc, f"Music: {SND.by_id(tr)['title']}")
            st.rerun()
        if b2.button("Remove music", width="stretch", disabled=not m, key=f"mdel_{k}"):
            doc["music"] = None
            store.commit(doc, "Music removed")
            st.rerun()

    if sounds:
        with st.expander(f"All sounds in the video ({len(sounds)})"):
            for x in sorted(sounds, key=lambda y: (y.get("scene", 0), y.get("offset", 0))):
                st.markdown(f"- scene {x.get('scene')} +{float(x.get('offset', 0)):.1f}s — {html.escape(_sound_label(x['sound']))}")
