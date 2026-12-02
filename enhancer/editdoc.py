"""The edit document: what the user (and AI) chose for every scene.

Stored in <output>/edits/edit.json with an undo/redo history. The original video and
ScriptSync's files are never touched; exports go to <output>/edits/renders/.

A fresh edit looks exactly like the original (no motion, hard cuts). Manual changes,
accepted AI recommendations and AI instructions all change this one document.
"""

from __future__ import annotations

import copy
import json
import re
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Optional

MOTIONS = {
    "none": "No movement",
    "zoom_in": "Zoom in",
    "zoom_out": "Zoom out",
    "pan_left": "Pan left",
    "pan_right": "Pan right",
    "pan_up": "Pan up",
    "pan_down": "Pan down",
    "push_in_fast": "Fast push-in",
    "drift": "Gentle drift",
}
from .fx import EFFECT_GROUPS, EFFECTS, TRANSITION_GROUPS, TRANSITIONS  # noqa: E402,F401
CURVES = {"smooth": "Smooth (steady)", "ease": "Ease in-out", "fast": "Fast start", "slow-start": "Slow start",
          "linear": "Linear"}

DEFAULT_SCENE = {
    "motion": "none", "amount": 0.06, "focus": [0.5, 0.5], "curve": "smooth", "move_portion": 1.0,
    "transition_in": "cut", "transition_seconds": 0.5,
    "entry": "none", "shake": 0.0,
    "punch_words": [], "punch_times": [], "punch": 0.04, "punch_hold": 0.8,
    "effects": [],                     # [{"id", "strength" 0..1, "from" s, "to" s|None}] - seconds inside the scene
    "transition_sound": "", "transition_sound_vol": 0.8,
}
LIMITS = {"amount": (0.0, 0.35), "move_portion": (0.3, 1.0), "transition_seconds": (0.1, 2.0), "shake": (0.0, 1.0),
          "punch": (0.0, 0.2), "punch_hold": (0.2, 3.0)}
EDITABLE = set(DEFAULT_SCENE) - {"punch_times"}
MAX_HISTORY = 60


def edit_dir(out_dir: Path) -> Path:
    d = out_dir / "edits"
    d.mkdir(exist_ok=True)
    return d


def _words(audio: Path) -> list[dict]:
    files = sorted(audio.parent.glob(audio.name + ".*.words.json"), key=lambda p: p.stat().st_mtime)
    if not files:
        return []
    try:
        return json.loads(files[-1].read_text(encoding="utf-8")).get("words", [])
    except Exception:  # noqa: BLE001
        return []


def new_edit(out_dir: Path) -> dict:
    tl = json.loads((out_dir / "timeline.json").read_text(encoding="utf-8"))
    words = _words(Path(tl["audio_path"]))
    scenes = []
    for i, seg in enumerate(tl["segments"]):
        s0, s1 = float(seg["start"]), float(seg["end"])
        sc = copy.deepcopy(DEFAULT_SCENE)
        sc.update({"index": i + 1, "start": s0, "end": s1, "text": seg.get("text", ""),
                   "image_path": seg.get("image_path"),
                   "words": [[w["text"].strip(), round(float(w["start"]), 2)] for w in words
                             if s0 - 0.05 <= float(w["start"]) < s1]})
        scenes.append(sc)
    st = tl["settings"]
    return {"version": 1, "created": time.time(), "W": int(st["width"]), "H": int(st["height"]),
            "fps": int(st.get("fps", 30)), "duration": float(tl["duration"]), "fade_in": 0.0, "fade_out": 0.0,
            "scenes": scenes}


# ------------------------------------------------------------------ store with undo / redo

class EditStore:
    """edit.json + history.json (list of snapshots and the current position)."""

    def __init__(self, out_dir: Path):
        self.dir = edit_dir(out_dir)
        self.out_dir = out_dir
        self.path = self.dir / "edit.json"
        self.hpath = self.dir / "history.json"
        if not self.path.exists():
            doc = new_edit(out_dir)
            self._write(doc)
            self._write_hist({"stack": [{"label": "Start (same as original)", "doc": doc}], "pos": 0})

    def _write(self, doc: dict) -> None:
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(doc, indent=1), encoding="utf-8")
        tmp.replace(self.path)

    def _hist(self) -> dict:
        try:
            return json.loads(self.hpath.read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001
            return {"stack": [{"label": "Start", "doc": self.doc()}], "pos": 0}

    def _write_hist(self, h: dict) -> None:
        tmp = self.hpath.with_suffix(".tmp")
        tmp.write_text(json.dumps(h), encoding="utf-8")
        tmp.replace(self.hpath)

    def doc(self) -> dict:
        # normalise: edits saved by an older version get the new fields (effects, sounds ...)
        return normalise(json.loads(self.path.read_text(encoding="utf-8")))

    def commit(self, doc: dict, label: str) -> None:
        doc = normalise(doc)
        h = self._hist()
        stack = h["stack"][: h["pos"] + 1]
        stack.append({"label": label, "doc": doc, "at": time.time()})
        stack = stack[-MAX_HISTORY:]
        self._write(doc)
        self._write_hist({"stack": stack, "pos": len(stack) - 1})

    def can_undo(self) -> bool:
        return self._hist()["pos"] > 0

    def can_redo(self) -> bool:
        h = self._hist()
        return h["pos"] < len(h["stack"]) - 1

    def undo(self) -> Optional[str]:
        h = self._hist()
        if h["pos"] == 0:
            return None
        label = h["stack"][h["pos"]]["label"]
        h["pos"] -= 1
        self._write(h["stack"][h["pos"]]["doc"])
        self._write_hist(h)
        return label

    def redo(self) -> Optional[str]:
        h = self._hist()
        if h["pos"] >= len(h["stack"]) - 1:
            return None
        h["pos"] += 1
        self._write(h["stack"][h["pos"]]["doc"])
        self._write_hist(h)
        return h["stack"][h["pos"]]["label"]

    def history_labels(self) -> tuple[list[str], int]:
        h = self._hist()
        return [x["label"] for x in h["stack"]], h["pos"]


# ------------------------------------------------------------------ validation

def _clamp(k: str, v: float) -> float:
    lo, hi = LIMITS[k]
    return round(min(hi, max(lo, float(v))), 3)


def punch_times_for(sc: dict) -> list[float]:
    out = []
    norm = lambda w: re.sub(r"[^\w]", "", str(w).lower())  # noqa: E731
    for w in sc.get("punch_words", []):
        target = norm(str(w).split()[0]) if str(w).split() else ""
        hit = next((t for txt, t in sc.get("words", []) if norm(txt) == target), None)
        if hit is None and target:
            pos = sc["text"].lower().find(str(w).lower())
            if pos >= 0:
                hit = sc["start"] + (sc["end"] - sc["start"]) * pos / max(1, len(sc["text"]))
        if hit is not None and sc["start"] <= hit < sc["end"] - 0.2 and all(abs(hit - x) > 0.8 for x in out):
            out.append(round(hit, 2))
    return sorted(out)


def normalise(doc: dict) -> dict:
    for i, sc in enumerate(doc["scenes"]):
        for k, v in DEFAULT_SCENE.items():
            sc.setdefault(k, copy.deepcopy(v))
        if sc["motion"] not in MOTIONS:
            sc["motion"] = "none"
        if sc["transition_in"] not in TRANSITIONS or i == 0:
            sc["transition_in"] = "cut" if i == 0 else "crossfade"
        if sc["curve"] not in CURVES:
            sc["curve"] = "smooth"
        if sc["entry"] not in ("none", "pop"):
            sc["entry"] = "none"
        for k in LIMITS:
            sc[k] = _clamp(k, sc[k])
        fx, fy = sc["focus"]
        sc["focus"] = [round(min(1, max(0, float(fx))), 3), round(min(1, max(0, float(fy))), 3)]
        sc["punch_words"] = [str(w) for w in sc["punch_words"] if str(w).strip()][:4]
        sc["punch_times"] = punch_times_for(sc)
        dur = sc["end"] - sc["start"]
        effs = []
        for ef in sc.get("effects") or []:
            if isinstance(ef, str):
                ef = {"id": ef}
            if not isinstance(ef, dict) or ef.get("id") not in EFFECTS:
                continue
            fr = round(min(max(0.0, float(ef.get("from") or 0.0)), max(0.0, dur - 0.1)), 2)
            to = ef.get("to")
            to = None if to in (None, "") or float(to) >= dur - 0.01 else round(max(fr + 0.1, float(to)), 2)
            effs.append({"id": ef["id"], "strength": round(min(1.0, max(0.05, float(ef.get("strength", 0.6)))), 2),
                         "from": fr, "to": to})
        sc["effects"] = effs[:8]
        sc["transition_sound_vol"] = round(min(2.0, max(0.0, float(sc.get("transition_sound_vol", 0.8)))), 2)
        if i == 0:
            sc["transition_sound"] = ""
    doc.setdefault("sounds", [])
    doc["sounds"] = [x for x in doc["sounds"] if isinstance(x, dict) and x.get("sound")]
    doc.setdefault("music", None)
    return doc


def set_fields(doc: dict, scene_indexes: list[int], changes: dict[str, Any]) -> list[str]:
    """Apply field changes to the given scenes (1-based). Returns human-readable notes."""
    notes = []
    for sc in doc["scenes"]:
        if sc["index"] not in scene_indexes:
            continue
        for k, v in changes.items():
            if k not in EDITABLE:
                continue
            if k == "focus" and isinstance(v, (list, tuple)) and len(v) == 2:
                sc[k] = [float(v[0]), float(v[1])]
            elif k in LIMITS:
                try:
                    sc[k] = _clamp(k, v)
                except (TypeError, ValueError):
                    continue
            elif k == "punch_words":
                sc[k] = [str(w) for w in (v if isinstance(v, list) else [v])]
            else:
                sc[k] = v
        notes.append(f"scene {sc['index']}")
    normalise(doc)
    return notes


# ------------------------------------------------------------------ AI recommendations → edit fields

def from_plan_item(p: dict) -> dict:
    """Director plan entry → edit fields (a recommendation the user can accept)."""
    return {"motion": p.get("motion", "none") if p.get("motion") in MOTIONS else "none",
            "amount": p.get("amount", 0.06), "focus": p.get("focus", [0.5, 0.5]),
            "transition_in": p.get("transition_in", "cut"),
            "transition_seconds": max(0.1, p.get("transition_seconds", 0.5) or 0.5),
            "entry": p.get("entry", "none"), "shake": 0.5 if p.get("shake") else 0.0,
            "punch_words": p.get("punch_words", []), "why": p.get("mood", "")}


def describe(sc: dict) -> str:
    bits = [MOTIONS.get(sc.get("motion", "none"), "")]
    if sc.get("motion", "none") != "none":
        bits[-1] += f" {round(sc.get('amount', 0.06) * 100)}%"
    if sc.get("transition_in", "cut") != "cut":
        bits.append(f"{TRANSITIONS[sc['transition_in']]} {sc.get('transition_seconds', 0.5):.1f}s")
    if sc.get("punch_words"):
        bits.append("punch: " + ", ".join(sc["punch_words"]))
    if sc.get("entry") == "pop":
        bits.append("pop")
    if sc.get("shake", 0) > 0:
        bits.append("shake")
    for ef in sc.get("effects") or []:
        bits.append(EFFECTS.get(ef.get("id"), ef.get("id", "")))
    if sc.get("transition_sound"):
        bits.append("🔊")
    return " · ".join(b for b in bits if b)


# ------------------------------------------------------------------ AI instructions

TRANSITION_SOUNDS = ["syn-whoosh-soft", "syn-whoosh-fast", "syn-whoosh-deep", "syn-swish-short", "syn-swell-reverse",
                     "syn-boom", "syn-braam", "syn-glitch", "syn-camera-shutter", "syn-ding-reveal"]

INSTRUCTION_SYSTEM = """You are the editing assistant inside a CapCut-like video editor. The video is a list of \
scenes; each scene is one still picture shown while the narrator reads its text. The user gives you an \
instruction (English, Urdu, Roman Urdu or Hindi). Turn it into precise changes.

Fields you may set per scene (and their allowed values):
- motion: one of %s
- amount: zoom strength 0.0-0.35 (0.04 subtle, 0.08 normal, 0.15 strong)
- focus: [x, y] point to zoom toward, 0..1 (0.5,0.5 = centre; x left->right, y top->bottom)
- curve: one of %s ; move_portion: 0.3-1.0 (smaller = the move finishes faster)
- transition_in: how the scene ARRIVES, one of %s (scene 1 is always cut)
- transition_seconds: 0.1-2.0
- entry: "pop" or "none"; shake: 0.0-1.0
- effects: list of visual effects on the scene, each {"id": one of %s, "strength": 0.1-1.0, "from": seconds into \
the scene (default 0), "to": seconds or null = to the end}. Setting effects REPLACES the scene's list; [] removes all.
- transition_sound: sound played at the transition into the scene: "" (none) or one of %s
- punch_words: list of words copied from the scene text for a quick punch-in zoom; punch: 0.0-0.2 strength; \
punch_hold: seconds 0.2-3.0

Answer with ONLY JSON:
{"changes": [{"scenes": [numbers] or "all", "set": {field: value, ...}}], "reply": "one short sentence telling \
the user what you changed, in the user's language and script — if they wrote Roman Urdu (Urdu in Latin letters) reply in Roman Urdu with Latin letters, never Hindi/Devanagari"}
If the instruction is unclear, return {"changes": [], "reply": "a short question"}.""" % (
    list(MOTIONS), list(CURVES), list(TRANSITIONS), list(EFFECTS), TRANSITION_SOUNDS)


def instruction_messages(doc: dict, instruction: str, selected: Optional[int]) -> list:
    lines = []
    for sc in doc["scenes"]:
        lines.append(f"Scene {sc['index']} ({sc['start']:.1f}-{sc['end']:.1f}s) now: {describe(sc) or 'no effect'}"
                     f" | text: \"{sc['text'][:220]}\"")
    sel = f"\nThe user currently has scene {selected} selected (\"this scene\" means scene {selected})." \
        if selected else ""
    return [{"role": "system", "content": INSTRUCTION_SYSTEM},
            {"role": "user", "content": "Scenes:\n" + "\n".join(lines) + sel + f"\n\nInstruction: {instruction}"}]


def parse_instruction(text: str, n_scenes: int) -> dict:
    text = re.sub(r"<think>.*?</think>", "", text, flags=re.S)
    m = re.search(r"\{.*\}", text, flags=re.S)
    if not m:
        raise ValueError("no JSON")
    data = json.loads(m.group(0))
    changes = []
    for ch in data.get("changes", []):
        sc = ch.get("scenes")
        if sc == "all":
            idx = list(range(1, n_scenes + 1))
        else:
            idx = [int(x) for x in (sc if isinstance(sc, list) else [sc]) if str(x).isdigit() and
                   1 <= int(x) <= n_scenes]
        st = {k: v for k, v in (ch.get("set") or {}).items() if k in EDITABLE}
        if idx and st:
            changes.append({"scenes": idx, "set": st})
    return {"changes": changes, "reply": str(data.get("reply", ""))[:400]}


# ------------------------------------------------------------------ rendering an edit

@dataclass
class _S:
    index: int
    start: float
    duration: float
    image_path: Optional[str]


def to_job(doc: dict, sources: list[str], window: Optional[tuple[float, float]] = None,
           size: Optional[tuple[int, int]] = None, fps: Optional[int] = None) -> dict:
    """Edit document → renderer job (optionally only a time window, smaller size / fps for previews)."""
    scenes = doc["scenes"]
    a = window[0] if window else 0.0
    b = window[1] if window else doc["duration"]
    js = []
    for i, sc in enumerate(scenes):
        tin = sc["transition_seconds"] if sc["transition_in"] != "cut" else 0.0
        nxt = scenes[i + 1] if i + 1 < len(scenes) else None
        tout = nxt["transition_seconds"] if nxt and nxt["transition_in"] != "cut" else 0.0
        dur = sc["end"] - sc["start"]
        js.append({"start": sc["start"] - a, "end": sc["end"] - a, "source": sources[i],
                   "motion": sc["motion"], "amount": sc["amount"], "focus": sc["focus"], "box": None,
                   "curve": sc["curve"], "move_portion": sc["move_portion"],
                   "entry": sc["entry"], "pop": 1.0 if sc["entry"] == "pop" else 0.0,
                   "punch_times": [t - a for t in sc["punch_times"]], "punch": sc["punch"],
                   "punch_secs": (0.18, sc["punch_hold"], 0.6), "shake": sc["shake"] > 0, "shake_amp": sc["shake"],
                   "look": "neutral", "grade": 0.0, "vignette": 0.0,
                   "transition": sc["transition_in"], "tin": min(tin, dur * 0.6), "tout": min(tout, dur * 0.6),
                   "effects": [{"id": ef["id"], "strength": ef["strength"],
                                "t0": sc["start"] - a + ef["from"] - (min(tin, dur * 0.6) / 2 if ef["from"] <= 0 else 0),
                                "t1": (sc["start"] - a + ef["to"]) if ef.get("to") is not None
                                else sc["end"] - a + min(tout, dur * 0.6) / 2}
                               for ef in sc.get("effects", [])]})
    js = [x for x in js if x["end"] > 0 and x["start"] < b - a]
    W, H = size or (doc["W"], doc["H"])
    return {"W": W, "H": H, "fps": fps or doc["fps"], "duration": b - a, "scenes": js,
            "fade_in": doc.get("fade_in", 0.0), "fade_out": doc.get("fade_out", 0.0)}


def sound_placements(doc: dict) -> list[dict]:
    """Every sound in the edit as absolute placements for sounds.mix()."""
    from .sounds import by_id
    out = []
    scenes = doc["scenes"]
    n = len(scenes)
    for sc in scenes:
        sid = sc.get("transition_sound")
        if sid and sc["index"] > 1:
            it = by_id(sid)
            if it:
                tin = sc["transition_seconds"] if sc["transition_in"] != "cut" else 0.0
                lead = max(tin / 2, min(0.45, it["duration"] * 0.45))
                out.append({"path": it["path"], "start": max(0.0, sc["start"] - lead), "id": sid,
                            "volume": sc.get("transition_sound_vol", 0.8)})
    for x in doc.get("sounds", []):
        it = by_id(x["sound"])
        if not it:
            continue
        k = min(n, max(1, int(x.get("scene", 1))))
        start = scenes[k - 1]["start"] + float(x.get("offset", 0.0))
        p = {"path": it["path"], "start": start, "volume": float(x.get("volume", 0.8)), "id": x["sound"]}
        if x.get("until_scene"):
            u = min(n, max(k, int(x["until_scene"])))
            p["length"] = max(0.5, scenes[u - 1]["end"] - start)
            p["fade_in"], p["fade_out"] = float(x.get("fade_in", 0.6)), float(x.get("fade_out", 1.0))
        out.append(p)
    m = doc.get("music")
    if m and m.get("sound"):
        it = by_id(m["sound"])
        if it:
            a = scenes[min(n, max(1, int(m.get("from_scene", 1)))) - 1]["start"]
            b = scenes[min(n, max(1, int(m.get("to_scene", n)))) - 1]["end"]
            out.append({"path": it["path"], "start": a, "length": max(1.0, b - a), "id": m["sound"],
                        "volume": float(m.get("volume", 0.15)), "fade_in": 1.5, "fade_out": 2.5})
    return out


def mixed_audio(doc: dict, out_dir: Path, mp4: Path) -> Path:
    """The voice-over with all sounds on top (cached), or the original audio if there are no sounds."""
    from .sounds import mix, placements_key
    places = sound_placements(doc)
    if not places:
        return mp4
    dest = edit_dir(out_dir) / "audio" / f"mix_{placements_key(places, mp4)}.m4a"
    if not dest.exists():
        for old in dest.parent.glob("mix_*.m4a"):
            old.unlink(missing_ok=True)
        mix(mp4, places, doc["duration"], dest)
    return dest


def sources_for(doc: dict, out_dir: Path) -> list[str]:
    from .__main__ import _sources
    tl = json.loads((out_dir / "timeline.json").read_text(encoding="utf-8"))
    mp4 = out_dir / f"{Path(tl['audio_path']).stem}.mp4"
    fake = [_S(sc["index"], sc["start"], sc["end"] - sc["start"], sc.get("image_path")) for sc in doc["scenes"]]
    return _sources(tl, fake, mp4, edit_dir(out_dir))


def render_edit(out_dir: Path, dest: Path, window: Optional[tuple[float, float]] = None,
                size: Optional[tuple[int, int]] = None, fps: Optional[int] = None, workers: int = 1,
                doc: Optional[dict] = None, preset: str = "veryfast", crf: int = 18) -> Path:
    from .render import render
    from .util import ffmpeg
    doc = normalise(doc or EditStore(out_dir).doc())
    tl = json.loads((out_dir / "timeline.json").read_text(encoding="utf-8"))
    mp4 = out_dir / f"{Path(tl['audio_path']).stem}.mp4"
    job = to_job(doc, sources_for(doc, out_dir), window, size, fps)
    audio = mixed_audio(doc, out_dir, mp4)
    src_audio = audio
    dest.parent.mkdir(parents=True, exist_ok=True)
    if window:
        audio = dest.with_suffix(".m4a")
        subprocess.run([ffmpeg(), "-v", "error", "-y", "-ss", f"{window[0]:.3f}", "-t", f"{window[1] - window[0]:.3f}",
                        "-i", str(src_audio), "-vn", "-c:a", "aac", "-b:a", "128k", str(audio)], check=True,
                       creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    dest.parent.mkdir(parents=True, exist_ok=True)
    return render(job, audio, dest, workers=workers, preset=preset, crf=crf)
