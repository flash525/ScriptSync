"""Streamlit review screen: align, review, edit times, swap images and export.

Run with:  scriptsync ui   (or: streamlit run scriptsync/review_ui.py)
"""

from __future__ import annotations

import base64
import io
import logging
import time
from pathlib import Path
from typing import Optional

import pandas as pd
import streamlit as st
from PIL import Image, ImageOps

from scriptsync.config import Config, MissingImagePolicy, PartsMode, load_config, load_user_state, save_user_state
from scriptsync.exporters.capcut import detect_drafts_dir
from scriptsync.images import IMAGE_EXTENSIONS
from scriptsync.models import FitMode, Timeline
from scriptsync.pipeline import Target, align_project, export_timeline
from scriptsync.preview import prepare_preview
from scriptsync.scene_player import scene_player
from scriptsync.timeline import format_time, load_timeline, make_contiguous, move_boundary, summarize, validate_timeline

logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
st.set_page_config(page_title="ScriptSync review", layout="wide")

BLACK = "(black frame)"


@st.cache_data(show_spinner=False, max_entries=2000)
def thumbnail(path: str, mtime: float, size: int = 160) -> str:
    """Return a small JPEG thumbnail as a data URI (cached by path + mtime)."""
    with Image.open(path) as img:
        img = ImageOps.exif_transpose(img).convert("RGB")
        img.thumbnail((size, size))
        buf = io.BytesIO()
        img.save(buf, format="JPEG", quality=80)
    return "data:image/jpeg;base64," + base64.b64encode(buf.getvalue()).decode()


def thumb_for(path: Optional[str]) -> Optional[str]:
    if not path or not Path(path).is_file():
        return None
    return thumbnail(path, Path(path).stat().st_mtime)


def save_uploads(files, folder: Path) -> list[Path]:
    folder.mkdir(parents=True, exist_ok=True)
    saved = []
    for f in files:
        target = folder / Path(f.name).name
        target.write_bytes(f.getbuffer())
        saved.append(target)
    return saved


def base_config() -> Config:
    try:
        return load_config()
    except Exception as exc:
        st.sidebar.warning(f"config.yaml ignored: {exc}")
        return Config()


MODELS = ["small.en", "medium.en", "base.en", "tiny", "base", "small", "medium", "large-v3"]


def open_project(tl: Timeline, path: Path, config: Config) -> None:
    st.session_state.timeline = tl
    st.session_state.timeline_path = path
    st.session_state.config = config
    st.session_state.editor_version = st.session_state.get("editor_version", 0) + 1


# ---------------------------------------------------------------- sidebar: settings + open saved project
cfg = base_config()
st.sidebar.title("ScriptSync")
with st.sidebar.expander("Open a saved project", expanded=False):
    tl_path = st.text_input("timeline.json", value=str(Path("output/timeline.json").resolve()))
    if st.button("Open"):
        try:
            open_project(load_timeline(tl_path), Path(tl_path), cfg)
        except Exception as exc:
            st.error(str(exc))

with st.sidebar.expander("Settings", expanded=False):
    language = st.text_input("Language (en, de, ur, hi, ar, fr, es ... or auto)", value=cfg.language or "auto",
                             help="German = de. Non-English languages automatically use a multilingual speech model.")
    default_model = cfg.model if cfg.model != "medium" else "small.en"
    model = st.selectbox("Speech model (bigger = slower, more accurate)", MODELS,
                         index=MODELS.index(default_model) if default_model in MODELS else 0)
    parts_mode = st.selectbox("Parts marked by", [m.value for m in PartsMode], index=[m.value for m in PartsMode].index(cfg.parts_mode.value))
    threshold = st.slider("Review threshold", 0.0, 1.0, cfg.confidence_threshold, 0.05)
    missing = st.selectbox("Part without image", [m.value for m in MissingImagePolicy],
                           index=[m.value for m in MissingImagePolicy].index(cfg.missing_image.value))
    first_word = st.checkbox("Start part 1 at first spoken word", value=not cfg.first_part_at_zero)

if st.session_state.get("timeline") is not None and st.sidebar.button("Start a new video"):
    st.session_state.pop("timeline")
    st.rerun()

# ---------------------------------------------------------------- main page: upload + match
timeline: Optional[Timeline] = st.session_state.get("timeline")
if timeline is None:
    st.title("ScriptSync")
    st.write("Upload your voice-over, script and images. ScriptSync listens to the voice, finds where each "
             "part of the script is spoken, and puts image 1 on Part 1, image 2 on Part 2, and so on.")

    st.subheader("Step 1 · Voice-over")
    up_audio = st.file_uploader("Voice-over (mp3, wav, m4a)", type=["mp3", "wav", "m4a"])
    st.subheader("Step 2 · Script")
    up_script = st.file_uploader("Script (.docx with 'Part 1:', 'Part 2:' ...)", type=["docx"])
    st.subheader("Step 3 · Images")
    up_images = st.file_uploader("Images named 1.jpg, 2.png, 3.jpg ... (select all of them at once)",
                                 type=[e.strip(".") for e in IMAGE_EXTENSIONS], accept_multiple_files=True)
    if up_images:
        st.caption(f"{len(up_images)} images selected")

    st.subheader("Step 4 · Match images to the voice")
    ready = bool(up_audio and up_script and up_images)
    if not ready:
        st.info("Upload all three to continue.")
    if st.button("Match images to the voice", type="primary", disabled=not ready):
        out_dir = Path("output").resolve() / f"{Path(up_audio.name).stem}_{time.strftime('%Y%m%d_%H%M%S')}"
        uploads = out_dir / "uploads"
        audio_path = save_uploads([up_audio], uploads)[0]
        script_path = save_uploads([up_script], uploads)[0]
        images_dir = uploads / "images"
        save_uploads(up_images, images_dir)

        run_cfg = cfg.merged(language=language, model=model, parts_mode=parts_mode, confidence_threshold=threshold,
                             missing_image=missing, first_part_at_zero=not first_word)
        bar = st.progress(0.0, text="Starting...")

        def on_progress(stage: str, fraction: float) -> None:
            label = {"transcribe": "Listening to the voice-over (first time also downloads the speech model)",
                     "align": "Matching script parts"}.get(stage, stage)
            bar.progress(min(1.0, fraction), text=f"{label}: {fraction:.0%}")

        try:
            tl = align_project(audio_path, script_path, images_dir, out_dir, run_cfg, on_progress)
        except Exception as exc:
            st.error(str(exc))
            st.stop()
        open_project(tl, out_dir / "timeline.json", run_cfg)
        st.rerun()
    st.stop()

st.title("Review & export")
st.caption("Check the parts marked ⚠, fix anything that's off, then press **Export to CapCut** at the bottom.")

config: Config = st.session_state.get("config", cfg)
timeline_path: Path = st.session_state.timeline_path

# ---------------------------------------------------------------- summary
summary = summarize(timeline)
c1, c2, c3, c4 = st.columns(4)
c1.metric("Parts", summary["parts"])
c2.metric("Matched", summary["matched"])
c3.metric("Needs review", summary["flagged"])
c4.metric("Duration", format_time(summary["duration"]))

# ---------------------------------------------------------------- scene-by-scene player
st.subheader("Scene player")
st.caption("Press **Play**: each image appears exactly while its script part is spoken. If an image comes too early "
           "or too late, pause at the right moment and press **This scene starts here** or **Next scene starts here**. "
           "Changes are saved automatically.")
try:
    with st.spinner("Preparing the player (first time only)..."):
        assets = prepare_preview(timeline)
except Exception as exc:
    st.error(f"Could not prepare the player: {exc}")
else:
    event = scene_player(timeline, assets, bool(st.get_option("server.enableStaticServing")),
                         resume=st.session_state.get("player_resume"))
    if event and event.get("nonce") != st.session_state.get("player_last_nonce"):
        st.session_state.player_last_nonce = event.get("nonce")
        if move_boundary(timeline, int(event["boundary"]), float(event["time"])):
            timeline.save(timeline_path)
            st.session_state.player_resume = {"time": float(event["time"]), "playing": bool(event.get("playing")),
                                              "token": event.get("nonce")}
            st.session_state.editor_version = st.session_state.get("editor_version", 0) + 1
            st.rerun()

# ---------------------------------------------------------------- editable table
st.subheader("Scene list")
image_choices: dict[str, Optional[str]] = {BLACK: None}
if timeline.images_dir and Path(timeline.images_dir).is_dir():
    for p in sorted(Path(timeline.images_dir).iterdir()):
        if p.suffix.lower() in IMAGE_EXTENSIONS:
            image_choices[p.name] = str(p.resolve())
for seg in timeline.segments:
    if seg.image_path:
        image_choices.setdefault(Path(seg.image_path).name, seg.image_path)
name_of = {v: k for k, v in image_choices.items()}

rows = [{
    "status": "⚠ review" if seg.needs_review else "✓",
    "part": f"{seg.part_index}" + (f".{seg.sub_index + 1}" if seg.sub_index else ""),
    "start": seg.start,
    "end": seg.end,
    "confidence": seg.confidence,
    "thumbnail": thumb_for(seg.image_path),
    "image": name_of.get(seg.image_path, BLACK),
    "text": seg.text,
} for seg in timeline.segments]

only_flagged = st.toggle("Show only parts that need review", value=False)
visible = [i for i, s in enumerate(timeline.segments) if s.needs_review or not only_flagged]

st.caption("Edit **start**, **end** or **image** directly in the table. Changing a part's end moves the next part's start.")
edited = st.data_editor(
    pd.DataFrame([rows[i] for i in visible], columns=list(rows[0])),
    key=f"editor_{st.session_state.get('editor_version', 0)}_{only_flagged}",
    hide_index=True,
    width="stretch",
    height=min(38 * (len(visible) + 1) + 4, 640),
    column_config={
        "status": st.column_config.TextColumn("Status", disabled=True, width="small"),
        "part": st.column_config.TextColumn("Part", disabled=True, width="small"),
        "start": st.column_config.NumberColumn("Start (s)", format="%.3f", min_value=0.0, max_value=timeline.duration, step=0.01),
        "end": st.column_config.NumberColumn("End (s)", format="%.3f", min_value=0.0, max_value=timeline.duration, step=0.01),
        "confidence": st.column_config.ProgressColumn("Confidence", min_value=0.0, max_value=1.0, format="%.2f"),
        "thumbnail": st.column_config.ImageColumn("Preview", width="small"),
        "image": st.column_config.SelectboxColumn("Image", options=list(image_choices), required=True),
        "text": st.column_config.TextColumn("Script text", disabled=True, width="large"),
    },
    disabled=["status", "part", "confidence", "thumbnail", "text"],
)


def apply_edits(tl: Timeline, edited_rows: list[dict], indices: list[int]) -> bool:
    """Apply table edits to the timeline; return True if anything changed."""
    changed = False
    segs = tl.segments
    for row, i in zip(edited_rows, indices):
        seg = segs[i]
        row_changed = False
        new_image = image_choices.get(row["image"])
        if new_image != seg.image_path:
            seg.image_path, row_changed = new_image, True
        if row["start"] is not None and abs(row["start"] - seg.start) > 1e-6:
            seg.start, row_changed = round(float(row["start"]), 3), True
            if i > 0:
                segs[i - 1].end = seg.start
        if row["end"] is not None and abs(row["end"] - seg.end) > 1e-6:
            seg.end, row_changed = round(float(row["end"]), 3), True
            if i + 1 < len(segs):
                segs[i + 1].start = seg.end
        if row_changed:
            seg.needs_review = False  # the user looked at this part and fixed it
            if "edited in review" not in seg.note:
                seg.note = (seg.note + "; " if seg.note else "") + "edited in review"
            changed = True
    if changed:
        make_contiguous(tl)
    return changed


if apply_edits(timeline, edited.to_dict("records"), visible):
    if not validate_timeline(timeline):
        timeline.save(timeline_path)
    st.session_state.editor_version = st.session_state.get("editor_version", 0) + 1
    st.rerun()

problems = validate_timeline(timeline)
if problems:
    st.error("Timeline problems: " + "; ".join(problems[:5]))

# ---------------------------------------------------------------- export
st.subheader("Save & export")
state = load_user_state()
default_drafts = config.capcut_drafts_dir or state.get("capcut_drafts_dir") or str(detect_drafts_dir() or "")
drafts_dir = st.text_input("CapCut drafts folder", value=default_drafts,
                           help="CapCut > Settings > Draft location. A new draft is created; existing projects are never changed.")
fit = st.selectbox("Image fit", [m.value for m in FitMode], index=[m.value for m in FitMode].index(timeline.settings.fit_mode.value))
e1, e2, e3 = st.columns(3)
zoom = e1.checkbox("Ken Burns zoom", value=config.zoom)
transitions = e2.checkbox("Cross-dissolve transitions", value=config.transitions)
subtitles = e3.checkbox("Subtitle track", value=config.subtitles)
export_cfg = config.merged(zoom=zoom, transitions=transitions, subtitles=subtitles, fit_mode=fit)
timeline.settings.fit_mode = FitMode(fit)

b1, b2, b3, b4 = st.columns(4)
if b1.button("Save timeline.json", disabled=bool(problems)):
    timeline.save(timeline_path)
    st.success(f"Saved {timeline_path}")


def do_export(target: Target) -> None:
    timeline.save(timeline_path)
    out_dir = timeline_path.parent
    drafts = Path(drafts_dir) if drafts_dir else None
    if target is Target.capcut and drafts and drafts.is_dir():
        state["capcut_drafts_dir"] = str(drafts)
        save_user_state(state)
    bar = st.progress(0.0, text="Exporting...")
    with st.spinner("Exporting..."):
        result = export_timeline(timeline, target, out_dir, export_cfg, drafts,
                                 progress=lambda stage, f: bar.progress(min(1.0, f), text=f"Rendering MP4: {f:.0%}"))
    bar.progress(1.0, text="Done")
    if result.fell_back:
        st.warning(f"CapCut export failed, rendered an MP4 instead.\n\n{result.error}")
    for kind, path in result.outputs.items():
        st.success(f"{kind.upper()}: {path}")
    if "capcut" in result.outputs:
        st.info("Open CapCut (restart it if it is running); the new draft is in your project list.")


if b2.button("Export to CapCut", type="primary", disabled=bool(problems)):
    do_export(Target.capcut)
if b3.button("Render MP4", disabled=bool(problems)):
    do_export(Target.mp4)
if b4.button("Export SRT", disabled=bool(problems)):
    do_export(Target.srt)
