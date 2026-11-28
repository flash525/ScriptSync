"""AI director: decides the edit for every scene of the finished video.

The AI only chooses from fixed lists (motion, transition, animation, look); the
renderer applies them. Everything is checked and repaired by rules, and if no AI
model is reachable the rules make the whole plan.
"""

from __future__ import annotations

import base64
import io
import json
import logging
import re
from typing import Optional

from PIL import Image

from .analyze import Scene
from .router import NoModelAvailable, Router

log = logging.getLogger(__name__)

MOTIONS = ["zoom_in", "zoom_out", "pan_left", "pan_right", "pan_up", "pan_down", "push_in_fast", "drift", "static"]
TRANSITIONS = ["cut", "crossfade", "dip_black", "flash", "slide_left", "slide_right", "wipe", "zoom_through",
               "whip", "circle"]
LOOKS = ["neutral", "warm", "cool", "dark", "vivid"]
ENTRIES = ["none", "pop"]

TRANSITION_SECONDS = {"cut": 0.0, "crossfade": 0.7, "dip_black": 0.8, "flash": 0.35, "slide_left": 0.5,
                      "slide_right": 0.5, "wipe": 0.6, "zoom_through": 0.55, "whip": 0.35, "circle": 0.7}

BATCH = 6

SYSTEM = """You are a professional YouTube video editor. A narrated video is finished: each scene is one still \
picture shown while the narrator reads that scene's text. You decide the edit that makes it feel alive and \
cinematic, like a skilled CapCut editor would, while serving the story.

For EVERY scene return one JSON object with exactly these keys:
- "scene": scene number
- "subject_box": [x0, y0, x1, y1] the most important subject in the picture, fractions 0..1 of width/height
- "mood": 2-4 words
- "motion": one of %s
   zoom_in = slow push toward the subject (focus, tension, revelation); zoom_out = reveal context / ending / \
loneliness; pan_* = travel across wide pictures or follow direction; push_in_fast = shock or sudden realisation; \
drift = calm gentle float; static = only if movement would hurt
- "intensity": 0.0-1.0 how strong the motion is (calm 0.2, normal 0.5, dramatic 0.9)
- "transition_in": how this scene arrives, one of %s
   cut = fast pace / same moment; crossfade = time passes, soft link; dip_black = new chapter, big time jump, \
dread; flash = shock, memory, sudden event; slide_*/whip = quick energetic change of place; wipe = moving on; \
zoom_through = diving deeper; circle = focus on something specific
- "entry": "pop" for a punchy arrival (impact, reveal, joke), else "none"
- "punch_words": 0-2 words copied exactly from the scene text that deserve a quick punch-in zoom (strong \
numbers, names, shocking words); [] if none
- "shake": true only for danger, panic, violence or loud action
- "look": one of %s  (colour grade that matches the mood)

Rules: vary the motions (never the same motion 3 times in a row); most transitions should be cut or crossfade \
with special ones only where they mean something; keep the subject in frame. Answer with ONLY a JSON array, \
no other text.""" % (MOTIONS, TRANSITIONS, LOOKS)


def _img_url(path: str, size: int = 640) -> str:
    with Image.open(path) as im:
        im = im.convert("RGB")
        im.thumbnail((size, size))
        buf = io.BytesIO()
        im.save(buf, format="JPEG", quality=80)
    return "data:image/jpeg;base64," + base64.b64encode(buf.getvalue()).decode()


def _scene_line(s: Scene) -> str:
    return (f"Scene {s.index} ({s.duration:.1f}s, pause before {s.pause_before:.1f}s, "
            f"{s.words_per_sec:.1f} words/s, picture brightness {s.brightness:.2f}, "
            f"measured subject centre {s.focus}): \"{s.text}\"")


def _messages(batch: list[Scene], story: str, with_images: bool) -> list:
    intro = (f"Whole story for context:\n{story}\n\nNow decide the edit for scenes "
             f"{batch[0].index}-{batch[-1].index}.")
    if not with_images:
        intro += (" You cannot see the pictures; use the text and the measured facts "
                  "(subject_box: use the measured subject centre).")
        return [{"role": "system", "content": SYSTEM},
                {"role": "user", "content": intro + "\n\n" + "\n".join(_scene_line(s) for s in batch)}]
    parts: list = [{"type": "text", "text": intro}]
    for s in batch:
        parts.append({"type": "text", "text": _scene_line(s)})
        parts.append({"type": "image_url", "image_url": {"url": _img_url(s.still)}})
    return [{"role": "system", "content": SYSTEM}, {"role": "user", "content": parts}]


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

def _rule_motion(s: Scene, prev: list[str]) -> str:
    fx, fy = s.focus
    if s.words_per_sec > 3.3 and s.duration < 4:
        options = ["push_in_fast", "zoom_in"]
    elif s.index == 1:
        options = ["zoom_in"]
    elif abs(fx - 0.5) > 0.12:
        options = ["pan_right" if fx > 0.5 else "pan_left", "zoom_in"]
    elif abs(fy - 0.5) > 0.12:
        options = ["pan_down" if fy > 0.5 else "pan_up", "zoom_out"]
    else:
        options = ["zoom_in", "zoom_out", "drift"]
    for o in options + MOTIONS:
        if prev[-2:] != [o, o] and (not prev or prev[-1] != o):
            return o
    return options[0]


def _rule_transition(s: Scene) -> str:
    if s.index == 1:
        return "cut"
    if s.pause_before >= 1.0:
        return "dip_black"
    if s.pause_before >= 0.45:
        return "crossfade"
    if s.words_per_sec > 3.0:
        return "cut"
    return "crossfade" if s.index % 3 else "slide_left"


def _rule_look(s: Scene) -> str:
    if s.brightness < 0.28:
        return "dark"
    if s.saturation > 0.45:
        return "vivid"
    return "neutral"


def rule_plan(s: Scene, prev_motions: list[str]) -> dict:
    return {"scene": s.index, "subject_box": s.focus_box, "mood": "", "motion": _rule_motion(s, prev_motions),
            "intensity": 0.5, "transition_in": _rule_transition(s), "entry": "none", "punch_words": [],
            "shake": False, "look": _rule_look(s), "source": "rules"}


def _clean(raw: dict, s: Scene, prev_motions: list[str], source: str) -> dict:
    """Validate one AI decision; anything invalid is replaced by the rule choice."""
    rule = rule_plan(s, prev_motions)
    out = dict(rule)
    out["source"] = source
    box = raw.get("subject_box")
    try:
        x0, y0, x1, y1 = [min(1.0, max(0.0, float(v))) for v in box]
        if x1 - x0 > 0.03 and y1 - y0 > 0.03:
            out["subject_box"] = [round(x0, 3), round(y0, 3), round(x1, 3), round(y1, 3)]
    except Exception:  # noqa: BLE001
        pass
    for key, allowed in (("motion", MOTIONS), ("transition_in", TRANSITIONS), ("look", LOOKS),
                         ("entry", ENTRIES)):
        v = str(raw.get(key, "")).strip().lower()
        if v in allowed:
            out[key] = v
    try:
        out["intensity"] = round(min(1.0, max(0.0, float(raw.get("intensity", 0.5)))), 2)
    except (TypeError, ValueError):
        pass
    out["mood"] = str(raw.get("mood", ""))[:40]
    out["shake"] = bool(raw.get("shake", False))
    words = raw.get("punch_words") or []
    lower = s.text.lower()
    out["punch_words"] = [str(w) for w in words if isinstance(w, str) and w.strip() and w.lower() in lower][:2]
    if prev_motions[-2:] == [out["motion"]] * 2:
        out["motion"] = _rule_motion(s, prev_motions)
    return out


def _finish(plan: list[dict], scenes: list[Scene]) -> list[dict]:
    """Global fixes: first scene arrives with a cut (the video fades in), transitions fit the scenes."""
    # one colour look for the whole video (most common choice) so scenes don't flicker;
    # scenes the director marked "dark" stay darker
    looks = [p["look"] for p in plan]
    main_look = max(set(looks), key=looks.count) if looks else "neutral"
    for p in plan:
        p["look"] = "dark" if p["look"] == "dark" else main_look
    special_run = 0
    for i, (p, s) in enumerate(zip(plan, scenes)):
        if i == 0:
            p["transition_in"] = "cut"
        tr = p["transition_in"]
        if tr not in ("cut", "crossfade"):
            special_run += 1
            if special_run > 2:
                p["transition_in"] = "crossfade"
                special_run = 0
        else:
            special_run = 0
        shortest = min(s.duration, scenes[i - 1].duration) if i else s.duration
        p["transition_seconds"] = round(min(TRANSITION_SECONDS[p["transition_in"]], shortest * 0.35), 2)
        if p["transition_seconds"] < 0.12:
            p["transition_in"], p["transition_seconds"] = "cut", 0.0
        x0, y0, x1, y1 = p["subject_box"]
        p["focus"] = [round((x0 + x1) / 2, 3), round((y0 + y1) / 2, 3)]
        p["punch_times"] = _punch_times(p["punch_words"], s)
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
        if hit is not None and s.start + 0.4 < hit < s.end - 0.4 and all(abs(hit - x) > 1.5 for x in times):
            times.append(round(hit, 2))
    return sorted(times)


def direct(scenes: list[Scene], router: Optional[Router], use_ai: bool = True) -> tuple[list[dict], dict]:
    story = "\n".join(f"{s.index}. {s.text}" for s in scenes)
    if len(story) > 6000:
        story = story[:6000] + " ..."
    plan: list[dict] = []
    info = {"batches": [], "models_used": []}
    for b in range(0, len(scenes), BATCH):
        batch = scenes[b:b + BATCH]
        answers: dict[int, dict] = {}
        source = "rules"
        if use_ai and router is not None:
            try:
                items, model = router.ask(lambda m, bt=batch: _messages(bt, story, m.vision),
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
                plan.append(_clean(answers[s.index], s, prev, source))
            else:
                plan.append(rule_plan(s, prev))
    return _finish(plan, scenes), info
