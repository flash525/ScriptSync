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
import time
from pathlib import Path

import streamlit as st
from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from enhancer import editdoc as ED  # noqa: E402

FLASH_ENV = Path(r"E:\flash-ai\.env")
MOTION_ICON = {"none": "▫️", "zoom_in": "🔍", "zoom_out": "🔭", "pan_left": "⬅️", "pan_right": "➡️", "pan_up": "⬆️",
               "pan_down": "⬇️", "push_in_fast": "💥", "drift": "🌫️"}
TRANS_ICON = {"cut": "", "crossfade": "◐", "dip_black": "●", "flash": "✦", "slide_left": "⇠", "slide_right": "⇢",
              "wipe": "▤", "zoom_through": "◎", "whip": "≋", "circle": "◯"}
EXAMPLES = ["Scene 3 par slow zoom in karo", "Sab scenes par 0.5 second crossfade lagao",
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
</style>
"""


# ------------------------------------------------------------------ helpers

def _load_keys() -> None:
    if FLASH_ENV.exists():
        for line in FLASH_ENV.read_text(encoding="utf-8").splitlines():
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
    tmp = Path(r"E:\tools\tmp") / "voice_instruction.wav"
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
    left, right = st.columns([1.55, 1], gap="large")
    with left:
        _preview_box(out, doc, sc, previews, renders)
        _timeline(scenes, sel)
    with right:
        tab_m, tab_s, tab_t = st.tabs(["🎛️ Manual", "💡 AI suggestions", "💬 Tell AI"])
        with tab_m:
            _inspector(store, doc, sc, rev, previews, out)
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
            key = json.dumps({k: sc[k] for k in ED.EDITABLE}, sort_keys=True) + str(sc["start"])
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


def _timeline(scenes: list[dict], sel: int) -> None:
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
                tr = TRANS_ICON.get(s["transition_in"], "")
                icons = MOTION_ICON.get(s["motion"], "") + (" 🎯" if s["punch_words"] else "") +                     (" ✨" if s["entry"] == "pop" else "") + (" 〰️" if s["shake"] > 0 else "")
                if st.button(f"{tr} {s['index']}".strip(), key=f"tl_{s['index']}", width="stretch",
                             type="primary" if s["index"] == sel else "secondary",
                             help=f"{mmss(s['start'])}–{mmss(s['end'])}: {s['text'][:120]}"):
                    st.session_state["ed_sel"] = s["index"]
                    st.rerun()
                st.markdown(f"<div class='tl-cap'>{icons or '▫️'} · {s['end'] - s['start']:.1f}s</div>",
                            unsafe_allow_html=True)
    st.caption("Click a scene to edit it.  ◐ crossfade · ● dip to black · 🔍 zoom in · 🔭 zoom out · 🎯 punch-in")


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

        st.markdown("###### 🔀 Transition into this scene")
        r1, r2 = st.columns(2)
        trans = r1.selectbox("Transition", list(ED.TRANSITIONS), index=list(ED.TRANSITIONS).index(sc["transition_in"]),
                             format_func=lambda x: ED.TRANSITIONS[x], key=f"tr_{k}", disabled=sc["index"] == 1)
        tsec = r2.slider("Duration (s)", 0.1, 2.0, float(sc["transition_seconds"]), 0.05, key=f"ts_{k}")

        st.markdown("###### ✨ Effects")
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
                                          help="Copies these settings (not focus/punch words) to every scene")
    changes = {"motion": motion, "amount": amount / 100, "curve": curve, "move_portion": portion / 100,
               "focus": [fx / 100, fy / 100], "transition_in": trans, "transition_seconds": tsec,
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
        store.commit(doc, f"All scenes: {ED.MOTIONS[motion]}, {ED.TRANSITIONS[trans]}")
        st.toast("Applied to all scenes")
        st.rerun()
    if st.button("↺ Reset this scene (like the original)", width="stretch", key=f"rs_{k}"):
        ED.set_fields(doc, [sc["index"]], {k2: v for k2, v in ED.DEFAULT_SCENE.items() if k2 in ED.EDITABLE})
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
