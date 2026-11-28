"""Look at the finished video: one still per scene + measured facts.

Scene list and text come from the tool's own timeline.json; the pictures are taken
from the exported MP4 itself, so the AI judges exactly what the viewer would see.
"""

from __future__ import annotations

import json
import logging
import re
import subprocess
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Optional

import numpy as np
from PIL import Image

from .util import ffmpeg

log = logging.getLogger(__name__)


@dataclass
class Scene:
    index: int                    # 1-based
    start: float
    end: float
    text: str
    image_path: Optional[str]
    still: str                    # JPEG taken from the finished MP4
    pause_before: float = 0.0     # silence before the first word of this scene
    words_per_sec: float = 0.0
    brightness: float = 0.0       # 0..1
    saturation: float = 0.0       # 0..1
    detail: float = 0.0           # 0..1 edge density
    focus: list = field(default_factory=lambda: [0.5, 0.5])        # where the interesting part is (0..1)
    focus_box: list = field(default_factory=lambda: [0.25, 0.25, 0.75, 0.75])
    words: list = field(default_factory=list)                        # [(text, start, end)] inside the scene

    @property
    def duration(self) -> float:
        return self.end - self.start


def _words_for(audio: Path) -> list[dict]:
    files = sorted(audio.parent.glob(audio.name + ".*.words.json"), key=lambda p: p.stat().st_mtime)
    if not files:
        return []
    try:
        return json.loads(files[-1].read_text(encoding="utf-8")).get("words", [])
    except Exception:  # noqa: BLE001
        return []


def _features(img: Image.Image) -> dict:
    small = img.convert("RGB").resize((256, 144))
    a = np.asarray(small, dtype=np.float32) / 255.0
    hsv = np.asarray(small.convert("HSV"), dtype=np.float32) / 255.0
    gray = a.mean(axis=2)
    gx = np.abs(np.diff(gray, axis=1))[:-1, :]
    gy = np.abs(np.diff(gray, axis=0))[:, :-1]
    energy = gx + gy
    # saliency-ish: strong edges + colour that differs from the average colour
    colour = np.linalg.norm(a[:-1, :-1] - a.mean(axis=(0, 1)), axis=2)
    sal = energy * 2 + colour * 0.5
    h, w = sal.shape
    yy, xx = np.mgrid[0:h, 0:w]
    centre_bias = 1.0 - 0.6 * (((xx / w - 0.5) ** 2 + (yy / h - 0.5) ** 2) ** 0.5)
    sal = sal * centre_bias
    thr = np.quantile(sal, 0.9)
    mask = sal >= thr
    if mask.sum() < 10:
        fx, fy, box = 0.5, 0.5, [0.25, 0.25, 0.75, 0.75]
    else:
        wts = sal * mask
        fx = float((wts * xx).sum() / wts.sum() / w)
        fy = float((wts * yy).sum() / wts.sum() / h)
        ys, xs = np.where(mask)
        box = [float(np.quantile(xs, 0.1) / w), float(np.quantile(ys, 0.1) / h),
               float(np.quantile(xs, 0.9) / w), float(np.quantile(ys, 0.9) / h)]
    return {"brightness": float(gray.mean()), "saturation": float(hsv[..., 1].mean()),
            "detail": float(min(1.0, energy.mean() * 12)), "focus": [round(fx, 3), round(fy, 3)],
            "focus_box": [round(v, 3) for v in box]}


def analyze(out_dir: Path, mp4: Path, work: Path) -> tuple[dict, list[Scene]]:
    timeline = json.loads((out_dir / "timeline.json").read_text(encoding="utf-8"))
    audio = Path(timeline["audio_path"])
    words = _words_for(audio)
    stills = work / "stills"
    stills.mkdir(parents=True, exist_ok=True)
    scenes: list[Scene] = []
    segs = timeline["segments"]
    for i, seg in enumerate(segs):
        start, end = float(seg["start"]), float(seg["end"])
        t = start + (end - start) * 0.5
        still = stills / f"scene_{i + 1:03d}.jpg"
        subprocess.run([ffmpeg(), "-v", "error", "-y", "-ss", f"{t:.3f}", "-i", str(mp4), "-frames:v", "1",
                        "-vf", "scale=768:-2", "-q:v", "3", str(still)], check=True)
        sc = Scene(index=i + 1, start=start, end=end, text=seg.get("text", ""),
                   image_path=seg.get("image_path"), still=str(still))
        with Image.open(still) as im:
            for k, v in _features(im).items():
                setattr(sc, k, v)
        inside = [w for w in words if start - 0.05 <= float(w["start"]) < end]
        sc.words = [(w["text"], float(w["start"]), float(w["end"])) for w in inside]
        if inside:
            sc.words_per_sec = round(len(inside) / max(0.5, end - start), 2)
            prev_end = max([float(w["end"]) for w in words if float(w["end"]) <= float(inside[0]["start"]) + 1e-3],
                           default=0.0)
            sc.pause_before = round(max(0.0, float(inside[0]["start"]) - prev_end), 2)
        else:
            sc.words_per_sec = round(len(re.findall(r"\w+", sc.text)) / max(0.5, end - start), 2)
        scenes.append(sc)
    log.info("analyzed %d scenes (%d words with timings)", len(scenes), len(words))
    return timeline, scenes


def scenes_json(scenes: list[Scene]) -> list[dict]:
    return [{k: v for k, v in asdict(s).items() if k not in ("words",)} for s in scenes]
