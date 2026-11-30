"""AI director: decides the edit for every scene of the finished video.

The AI only chooses from fixed lists (motion, transition, extras); the chosen STYLE
limits how strong everything is, and the renderer applies it. Every decision is
checked and repaired by rules; if no AI model is reachable the rules plan everything.
"""

from __future__ import annotations

import base64
import io
import json
import logging
import re
from typing import Optional

from PIL import Image

from . import styles
from .analyze import Scene
from .router import NoModelAvailable, Router

log = logging.getLogger(__name__)

MOTIONS = ["zoom_in", "zoom_out", "pan_left", "pan_right", "pan_up", "pan_down", "push_in_fast", "drift", "static"]
TRANSITIONS = ["cut", "crossfade", "dip_black", "flash", "slide_left", "slide_right", "wipe", "zoom_through",
               "whip", "circle"]
LOOKS = ["neutral", "warm", "cool", "dark", "vivid"]

BATCH = 6

MOTION_HELP = {
    "zoom_in": "slow push toward the subject (focus, tension, revelation)",
    "zoom_out": "slow pull back (reveal context, ending, loneliness)",
    "pan_left": "slow travel to the left across a wide picture", "pan_right": "slow travel to the right",
    "pan_up": "travel up (hope, looking up)", "pan_down": "travel down (sinking, looking down)",
    "push_in_fast": "quick push in (shock, sudden realisation)", "drift": "barely moving calm float",
}
TRANSITION_HELP = {
    "cut": "same moment / continuing action — the DEFAULT, use it most",
    "crossfade": "time passes or a soft link between places",
    "dip_black": "big time jump or new chapter — rare",
    "flash": "shock, memory, sudden event — rare", "zoom_through": "diving deeper into the story — rare",
    "slide_left": "quick energetic change of place", "slide_right": "quick energetic change of place",
    "wipe": "moving on", "whip": "fast energetic jump", "circle": "focus on one specific thing",
}


def system_prompt(style: dict) -> str:
    motions = "\n".join(f"   {m} = {MOTION_HELP[m]}" for m in style["motions"])
    trans = "\n".join(f"   {t} = {TRANSITION_HELP[t]}" for t in style["transitions"])
    extras = []
    if style["pop"]:
        extras.append('- "entry": "pop" for a punchy arrival (impact, reveal), else "none"')
    if style["shake"]:
        extras.append('- "shake": true ONLY for danger, panic or violence, else false')
    return f"""You are a top YouTube video editor. A narrated video is finished: each scene is one hand-made \
picture shown while the narrator reads that scene's text. Plan a tasteful edit that makes it feel alive WITHOUT \
distracting from the story. Restraint is quality: smooth, slow, purposeful camera moves; the picture's \
composition and the subject must stay fully visible.

For EVERY scene return one JSON object with these keys:
- "scene": scene number
- "subject_box": [x0, y0, x1, y1] the most important subject (person/object the narration is about), fractions \
0..1 of width/height. Include the whole subject (whole body/object), not just a face.
- "mood": 2-4 words
- "motion": one of:
{motions}
- "intensity": 0.0-1.0 (calm 0.2, normal 0.5, strong 0.8)
- "transition_in": how this scene arrives, one of:
{trans}
- "punch_words": 0-1 word copied exactly from the scene text that deserves a tiny emphasis zoom (a key number, \
name or shocking word). Use [] for most scenes.
{chr(10).join(extras)}

Rules: vary the motions (never the same motion 3 times in a row); alternate zoom_in and zoom_out so the video \
breathes; at least 60% of transitions must be "cut"; special transitions only where the story really changes. \
Answer with ONLY a JSON array, no other text."""


def _img_url(path: str, size: int = 640) -> str:
    with Image.open(path) as im:
        im = im.convert("RGB")
        im.thumbnail((size, size))
        buf = io.BytesIO()
        im.save(buf, format="JPEG", quality=80)
    return "data:image/jpeg;base64," + base64.b64encode(buf.getvalue()).decode()


def _scene_line(s: Scene) -> str:
    return (f"Scene {s.index} ({s.duration:.1f}s, pause before {s.pause_before:.1f}s, "
            f"{s.words_per_sec:.1f} words/s, measured subject area {s.focus_box}): \"{s.text}\"")


def _messages(batch: list[Scene], story: str, with_images: bool, style: dict) -> list:
    system = system_prompt(style)
    intro = (f"Whole story for context:\n{story}\n\nNow decide the edit for scenes "
             f"{batch[0].index}-{batch[-1].index}.")
    if not with_images:
        intro += (" You cannot see the pictures; use the text and the measured facts "
                  "(subject_box: use the measured subject area).")
        return [{"role": "system", "content": system},
                {"role": "user", "content": intro + "\n\n" + "\n".join(_scene_line(s) for s in batch)}]
    parts: list = [{"type": "text", "text": intro}]
    for s in batch:
        parts.append({"type": "text", "text": _scene_line(s)})
        parts.append({"type": "image_url", "image_url": {"url": _img_url(s.still)}})
    return [{"role": "system", "content": system}, {"role": "user", "content": parts}]


def _parse(text: str, batch: list[Scene]) -> list[dict]:
    text = re.sub(r"<think>.*?</think>", "", text, flags=re.S)
    m = re.search(r"\[.*\]", text, flags=re.S)
    if not m:
        raise ValueError("no JSON array in answer")
    items = json.loads(m.group(0))
    if not isinstance(items, list):
        raise ValueError("answer is not a list")
    by_scene = {}
    for it in items:
        if isinstance(it, dict) and "scene" in it:
            try:
                by_scene[int(it["scene"])] = it
            except (TypeError, ValueError):
                continue
    missing = [s.index for s in batch if s.index not in by_scene]
    if len(missing) > len(batch) // 3:
        raise ValueError(f"answer misses scenes {missing}")
    return [by_scene[s.index] for s in batch if s.index in by_scene]


# ----------------------------------------------------------------------------- rules

def _rule_motion(s: Scene, prev: list[str], style: dict) -> str:
    fx, fy = s.focus
    if s.index == 1:
        options = ["zoom_in"]
    elif abs(fx - 0.5) > 0.15:
        options = ["pan_right" if fx > 0.5 else "pan_left", "zoom_in"]
    else:
        options = ["zoom_out", "zoom_in"] if prev and prev[-1] == "zoom_in" else ["zoom_in", "zoom_out"]
    for o in options + style["motions"]:
        o = styles.fit_motion(o, style)
        if not prev or prev[-1] != o:
            return o
    return styles.fit_motion(options[0], style)


def _rule_transition(s: Scene, style: dict) -> str:
    if s.index == 1:
        return "cut"
    if s.pause_before >= 1.0:
        return styles.fit_transition("dip_black", style)
    if s.pause_before >= 0.6:
        return "crossfade"
    return "cut"


def rule_plan(s: Scene, prev_motions: list[str], style: dict) -> dict:
    return {"scene": s.index, "subject_box": s.focus_box, "mood": "", "motion": _rule_motion(s, prev_motions, style),
            "intensity": 0.5, "transition_in": _rule_transition(s, style), "entry": "none", "punch_words": [],
            "shake": False, "look": "neutral", "source": "rules"}


def _clean(raw: dict, s: Scene, prev_motions: list[str], source: str, style: dict) -> dict:
    """Validate one AI decision and keep it inside the style's limits."""
    out = rule_plan(s, prev_motions, style)
    out["source"] = source
    box = raw.get("subject_box")
    try:
        x0, y0, x1, y1 = [min(1.0, max(0.0, float(v))) for v in box]
        if x1 - x0 > 0.03 and y1 - y0 > 0.03:
            out["subject_box"] = [round(x0, 3), round(y0, 3), round(x1, 3), round(y1, 3)]
    except Exception:  # noqa: BLE001
        pass
    m = str(raw.get("motion", "")).strip().lower()
    if m in MOTIONS:
        out["motion"] = styles.fit_motion(m, style)
    t = str(raw.get("transition_in", "")).strip().lower()
    if t in TRANSITIONS:
        out["transition_in"] = styles.fit_transition(t, style)
    try:
        out["intensity"] = round(min(1.0, max(0.0, float(raw.get("intensity", 0.5)))), 2)
    except (TypeError, ValueError):
        pass
    out["mood"] = str(raw.get("mood", ""))[:40]
    out["entry"] = "pop" if style["pop"] and str(raw.get("entry", "")).lower() == "pop" else "none"
    out["shake"] = bool(style["shake"]) and bool(raw.get("shake", False))
    lk = str(raw.get("look", "")).strip().lower()
    out["look"] = lk if lk in LOOKS else "neutral"
    words = raw.get("punch_words") or []
    lower = s.text.lower()
    out["punch_words"] = [str(w) for w in words if isinstance(w, str) and w.strip() and w.lower() in lower][:1]
    if prev_motions[-2:] == [out["motion"]] * 2:
        out["motion"] = _rule_motion(s, prev_motions, style)
    return out


def _finish(plan: list[dict], scenes: list[Scene], style: dict) -> list[dict]:
    """Whole-video fixes: limits on rare transitions, punch-in spacing, one colour look."""
    looks = [p["look"] for p in plan]
    main_look = max(set(looks), key=looks.count) if looks else "neutral"
    max_dips = max(1, int(len(plan) * style["dip_share"]))
    dips = 0
    special_run = 0
    last_punch = -1e9
    for i, (p, s) in enumerate(zip(plan, scenes)):
        p["look"] = main_look
        if i == 0:
            p["transition_in"] = "cut"
        tr = p["transition_in"]
        if tr == "dip_black":
            if dips >= max_dips or s.pause_before < 0.5:
                p["transition_in"] = "crossfade"
            else:
                dips += 1
        if p["transition_in"] not in ("cut", "crossfade"):
            special_run += 1
            if special_run > 1:
                p["transition_in"] = "cut"
                special_run = 0
        else:
            special_run = 0
        secs = style["seconds"].get(p["transition_in"], 0.0)
        shortest = min(s.duration, scenes[i - 1].duration) if i else s.duration
        p["transition_seconds"] = round(min(secs, shortest * 0.3), 2)
        if p["transition_seconds"] < 0.12:
            p["transition_in"], p["transition_seconds"] = "cut", 0.0
        x0, y0, x1, y1 = p["subject_box"]
        p["focus"] = [round((x0 + x1) / 2, 3), round((y0 + y1) / 2, 3)]
        lo, hi = style["zoom"]
        p["amount"] = round(lo + (hi - lo) * p["intensity"], 4)
        times = []
        if style["punch"] > 0:
            for t in _punch_times(p["punch_words"], s):
                if t - last_punch >= style["punch_gap"]:
                    times.append(t)
                    last_punch = t
        p["punch_times"] = times
        if not times:
            p["punch_words"] = []
    return plan


def _punch_times(words: list[str], s: Scene) -> list[float]:
    times = []
    norm = lambda w: re.sub(r"[^\w]", "", w.lower())  # noqa: E731
    for w in words:
        target = norm(w.split()[0]) if w.split() else ""
        hit = next((t for (txt, t, _e) in s.words if norm(txt) == target), None)
        if hit is None and target:
            pos = s.text.lower().find(w.lower())
            if pos >= 0:
                hit = s.start + s.duration * pos / max(1, len(s.text))
        if hit is not None and s.start + 0.6 < hit < s.end - 1.0 and all(abs(hit - x) > 1.5 for x in times):
            times.append(round(hit, 2))
    return sorted(times)


def direct(scenes: list[Scene], router: Optional[Router], use_ai: bool = True,
           style_name: str | None = None) -> tuple[list[dict], dict]:
    style = styles.get(style_name)
    story = "\n".join(f"{s.index}. {s.text}" for s in scenes)
    if len(story) > 6000:
        story = story[:6000] + " ..."
    plan: list[dict] = []
    info = {"batches": [], "models_used": [], "style": style_name or styles.DEFAULT}
    for b in range(0, len(scenes), BATCH):
        batch = scenes[b:b + BATCH]
        answers: dict[int, dict] = {}
        source = "rules"
        if use_ai and router is not None:
            try:
                items, model = router.ask(lambda m, bt=batch: _messages(bt, story, m.vision, style),
                                          lambda t, bt=batch: _parse(t, bt))
                answers = {int(it["scene"]): it for it in items}
                source = model.name
            except NoModelAvailable as exc:
                log.warning("AI director unavailable for scenes %d-%d: %s (rules used)",
                            batch[0].index, batch[-1].index, exc)
        info["batches"].append({"scenes": [batch[0].index, batch[-1].index], "decided_by": source})
        if source != "rules" and source not in info["models_used"]:
            info["models_used"].append(source)
        for s in batch:
            prev = [p["motion"] for p in plan]
            if s.index in answers:
                plan.append(_clean(answers[s.index], s, prev, source, style))
            else:
                plan.append(rule_plan(s, prev, style))
    return _finish(plan, scenes, style), info
