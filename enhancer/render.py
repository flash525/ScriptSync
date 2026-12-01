"""Render the enhanced video from the edit plan (code only, no AI).

Every frame: scene picture -> camera move (zoom / pan / punch-ins / shake / pop) ->
colour look + vignette -> transitions between scenes -> FFmpeg (H.264). The voice-over
is copied untouched from the tool's MP4.
"""

from __future__ import annotations

import logging
import math
import os
import subprocess
from multiprocessing import Pool
from pathlib import Path
from typing import Optional

import numpy as np
from PIL import Image, ImageChops, ImageEnhance, ImageFilter

from .util import ffmpeg

log = logging.getLogger(__name__)

SUPER = 1.5        # scene pictures are prepared 1.5x larger so zooms stay sharp
FADE_IN = 0.4
FADE_OUT = 0.8

LOOK = {  # colour, contrast, brightness, (r, g, b) gain, vignette strength
    "neutral": (1.05, 1.04, 1.00, (1.00, 1.00, 1.00), 0.16),
    "warm":    (1.08, 1.04, 1.01, (1.04, 1.00, 0.94), 0.18),
    "cool":    (0.92, 1.05, 0.99, (0.96, 1.00, 1.05), 0.20),
    "dark":    (0.90, 1.12, 0.93, (0.98, 1.00, 1.03), 0.34),
    "vivid":   (1.20, 1.08, 1.01, (1.00, 1.00, 1.00), 0.14),
}

# ---------------------------------------------------------------------- easing

def _c(p: float) -> float:
    return 0.0 if p < 0 else 1.0 if p > 1 else p


def ease(p: float) -> float:
    return 0.5 - 0.5 * math.cos(math.pi * _c(p))


def ease_out(p: float) -> float:
    return 1 - (1 - _c(p)) ** 3


def ease_io3(p: float) -> float:
    p = _c(p)
    return 4 * p ** 3 if p < 0.5 else 1 - (-2 * p + 2) ** 3 / 2


# ---------------------------------------------------------------------- worker state

_JOB: dict = {}
_BASES: dict = {}
_VIG: dict = {}


def _init(job: dict) -> None:
    global _JOB
    _JOB = job


def _base(i: int) -> Image.Image:
    """Scene picture, fitted like the tool does, at SUPER size (cached per worker).
    Colours stay original unless the style asks for a grade (then blended by its strength)."""
    if i in _BASES:
        return _BASES[i]
    if len(_BASES) > 3:
        _BASES.pop(next(iter(_BASES)))
    sc = _JOB["scenes"][i]
    W, H = _JOB["W"], _JOB["H"]
    img = Image.open(sc["source"]).convert("RGB")
    bw, bh = int(W * SUPER), int(H * SUPER)
    if img.size != (bw, bh):
        upscaled = img.width < bw
        img = img.resize((bw, bh), Image.LANCZOS)
        if upscaled:  # keep line art crisp after enlarging
            img = img.filter(ImageFilter.UnsharpMask(radius=1.6, percent=45, threshold=2))
    grade = float(sc.get("grade", 0.0))
    if grade > 0:
        col, con, bri, gain, _v = LOOK.get(sc["look"], LOOK["neutral"])
        g = ImageEnhance.Color(img).enhance(col)
        g = ImageEnhance.Contrast(g).enhance(con)
        if bri != 1.0:
            g = ImageEnhance.Brightness(g).enhance(bri)
        if gain != (1.0, 1.0, 1.0):
            r, gg, b = g.split()
            r = r.point(lambda v, k=gain[0]: min(255, int(v * k)))
            gg = gg.point(lambda v, k=gain[1]: min(255, int(v * k)))
            b = b.point(lambda v, k=gain[2]: min(255, int(v * k)))
            g = Image.merge("RGB", (r, gg, b))
        img = Image.blend(img, g, min(1.0, grade))
    _BASES[i] = img
    return img


def _vignette(strength: float) -> Image.Image:
    key = round(strength, 3)
    if key not in _VIG:
        W, H = _JOB["W"], _JOB["H"]
        y, x = np.ogrid[0:H, 0:W]
        d = np.sqrt(((x - W / 2) / (W / 2)) ** 2 + ((y - H / 2) / (H / 2)) ** 2) / math.sqrt(2)
        m = (1.0 - strength * np.clip((d - 0.35) / 0.65, 0, 1) ** 1.6) * 255
        _VIG[key] = Image.fromarray(m.astype(np.uint8), "L").convert("RGB")
    return _VIG[key]


def _solid(rgb: tuple) -> Image.Image:
    if rgb not in _VIG:
        _VIG[rgb] = Image.new("RGB", (_JOB["W"], _JOB["H"]), rgb)
    return _VIG[rgb]


# ---------------------------------------------------------------------- camera

def _glide(p: float) -> float:
    """Mostly constant speed (like a real camera dolly) with soft ends."""
    p = _c(p)
    return 0.75 * p + 0.25 * ease(p)


CURVES = {
    "smooth": _glide,                                   # near-constant speed, soft ends
    "ease": ease,                                       # slow start, slow end
    "fast": ease_out,                                   # quick start, settles
    "slow-start": lambda p: _c(p) ** 2,                 # builds up
    "linear": _c,
}


def _keep_in_view(c: float, half: float, lo: float, hi: float) -> float:
    """Move the view centre so the subject span [lo, hi] stays visible if it can."""
    if hi - lo >= 2 * half:
        return (lo + hi) / 2
    return min(max(c, hi - half), lo + half)


def _camera(sc: dict, t: float) -> tuple[float, float, float, float, float]:
    """zoom, centre x, centre y (0..1 of the picture), shake dx, dy (pixels) at time t."""
    t0, t1 = sc["start"], sc["end"]
    # the move runs over the whole visible time incl. transition overlaps
    a0, a1 = t0 - sc["tin"] / 2, t1 + sc["tout"] / 2
    span = max(0.1, (a1 - a0) * float(sc.get("move_portion", 1.0)))  # <1 = the move finishes earlier (faster)
    p = CURVES.get(sc.get("curve", "smooth"), _glide)((t - a0) / span)
    amt = sc["amount"]
    fx, fy = sc["focus"]
    m = sc["motion"]
    z, cx, cy = 1.0, 0.5, 0.5
    if m == "zoom_in":
        z = 1 + amt * p
        cx, cy = 0.5 + (fx - 0.5) * p, 0.5 + (fy - 0.5) * p
    elif m == "zoom_out":
        z = 1 + amt * (1 - p)
        cx, cy = 0.5 + (fx - 0.5) * (1 - p), 0.5 + (fy - 0.5) * (1 - p)
    elif m in ("pan_left", "pan_right", "pan_up", "pan_down"):
        z = 1 + amt
        span = (1 - 1 / z) / 2 * 0.9
        s = (p - 0.5) * 2 * span
        if m == "pan_right":
            cx = 0.5 + s
        elif m == "pan_left":
            cx = 0.5 - s
        elif m == "pan_down":
            cy = 0.5 + s
        else:
            cy = 0.5 - s
    elif m == "push_in_fast":
        q = ease_out((t - t0) / max(0.5, min(1.8, (t1 - t0) * 0.4)))
        z = 1 + amt * (0.8 * q + 0.2 * p)
        cx, cy = 0.5 + (fx - 0.5) * q, 0.5 + (fy - 0.5) * q
    elif m == "drift":
        z = 1 + amt * 0.5 + amt * 0.25 * p
        cx, cy = 0.5 + (fx - 0.5) * 0.3 * p, 0.5 + (fy - 0.5) * 0.3 * p
    pop = sc.get("pop", 0.0)
    if pop and sc["entry"] == "pop":
        z *= 1 + 0.05 * pop * (1 - ease_out((t - t0) / 0.45))
    rise, hold, fall = sc.get("punch_secs", (0.35, 1.2, 0.9))
    for tp in sc["punch_times"]:
        d = t - tp
        if -0.02 < d < rise + hold + fall:
            bump = ease(d / rise) if d < rise else 1.0 if d < rise + hold else 1 - ease((d - rise - hold) / fall)
            z *= 1 + sc.get("punch", 0.03) * bump
            cx += (fx - cx) * 0.4 * bump
            cy += (fy - cy) * 0.4 * bump
    # never crop the subject out of the frame
    box = sc.get("box")
    if box:
        half = 0.5 / z
        cx = _keep_in_view(cx, half, box[0], box[2])
        cy = _keep_in_view(cy, half, box[1], box[3])
    dx = dy = 0.0
    sh = sc.get("shake_amp", 0.0)
    if sc["shake"] and sh:
        dx = sh * (3.0 * math.sin(2 * math.pi * 1.1 * t) + 1.5 * math.sin(2 * math.pi * 2.3 * t + 1.7))
        dy = sh * (2.2 * math.sin(2 * math.pi * 1.4 * t + 0.4) + 1.2 * math.sin(2 * math.pi * 2.1 * t + 2.2))
        z = max(z, 1.02)
    return z, cx, cy, dx, dy


def _scene_frame(i: int, t: float, extra_zoom: float = 1.0) -> Image.Image:
    sc = _JOB["scenes"][i]
    W, H = _JOB["W"], _JOB["H"]
    z, cx, cy, dx, dy = _camera(sc, t)
    z *= extra_zoom
    base = _base(i)
    bw, bh = base.size
    vw, vh = bw / z, bh / z                      # visible part of the picture (source pixels)
    x0 = min(bw - vw, max(0.0, cx * bw - vw / 2 - dx * vw / W))
    y0 = min(bh - vh, max(0.0, cy * bh - vh / 2 - dy * vh / H))
    img = base.resize((W, H), Image.BICUBIC, box=(x0, y0, x0 + vw, y0 + vh))
    v = float(sc.get("vignette", 0.0))
    return ImageChops.multiply(img, _vignette(v)) if v > 0 else img


# ---------------------------------------------------------------------- transitions

def _hblur(img: Image.Image, strength: float) -> Image.Image:
    k = 1 + int(24 * strength)
    if k < 3:
        return img
    W, H = img.size
    return img.resize((max(8, W // k), H), Image.BILINEAR).resize((W, H), Image.BILINEAR)


def _mask_from_row(row: np.ndarray, H: int) -> Image.Image:
    return Image.fromarray((row * 255).astype(np.uint8)[None, :], "L").resize((row.size, H), Image.NEAREST)


def _transition(kind: str, a: float, A, B, i_out: int, i_in: int, t: float) -> Image.Image:
    W, H = _JOB["W"], _JOB["H"]
    if kind == "crossfade":
        return Image.blend(A(), B(), ease(a))
    if kind == "dip_black":
        return Image.blend(A(), _solid((0, 0, 0)), ease(a * 2)) if a < 0.5 else             Image.blend(_solid((0, 0, 0)), B(), ease(a * 2 - 1))
    if kind == "flash":
        return Image.blend(A(), _solid((255, 255, 255)), ease(a * 2)) if a < 0.5 else             Image.blend(_solid((255, 255, 255)), B(), ease(a * 2 - 1))
    if kind in ("slide_left", "slide_right", "whip"):
        e = ease_io3(a) if kind == "whip" else ease(a)
        off = int(round(e * W))
        sign = 1 if kind == "slide_right" else -1
        out = Image.new("RGB", (W, H))
        out.paste(A(), (sign * off, 0))
        out.paste(B(), (sign * (off - W), 0))
        return _hblur(out, math.sin(math.pi * a)) if kind == "whip" else out
    if kind == "wipe":
        x = np.arange(W, dtype=np.float32)
        edge = (-0.1 + 1.2 * ease(a)) * W
        return Image.composite(B(), A(), _mask_from_row(np.clip((edge - x) / (0.08 * W) + 0.5, 0, 1), H))
    if kind == "zoom_through":
        e = ease(a)
        mix = ease((a - 0.3) / 0.4)
        if mix <= 0:
            return _scene_frame(i_out, t, 1 + 0.35 * e * e)
        if mix >= 1:
            return _scene_frame(i_in, t, 1.22 - 0.22 * e)
        return Image.blend(_scene_frame(i_out, t, 1 + 0.35 * e * e), _scene_frame(i_in, t, 1.22 - 0.22 * e), mix)
    if kind == "circle":
        fx, fy = _JOB["scenes"][i_in]["focus"]
        key = ("dist", round(fx, 3), round(fy, 3))
        if key not in _VIG:
            y, x = np.ogrid[0:H, 0:W]
            _VIG[key] = np.sqrt((x - fx * W) ** 2 + (y - fy * H) ** 2).astype(np.float32)
        r = ease(a) * math.hypot(W, H) * 0.75
        m = np.clip((r - _VIG[key]) / 40.0 + 0.5, 0, 1)
        return Image.composite(B(), A(), Image.fromarray((m * 255).astype(np.uint8), "L"))
    return B() if a >= 0.5 else A()


def _frame(n: int) -> bytes:
    fps = _JOB["fps"]
    t = n / fps
    scenes = _JOB["scenes"]
    i = 0
    while i + 1 < len(scenes) and t >= scenes[i + 1]["start"]:
        i += 1
    out: Optional[Image.Image] = None
    # inside a transition window around the start of scene i (or of scene i+1)?
    for j in (i, i + 1):
        if 0 < j < len(scenes):
            d = scenes[j]["tin"]
            T = scenes[j]["start"]
            if d > 0 and T - d / 2 <= t < T + d / 2:
                a = (t - (T - d / 2)) / d
                out = _transition(scenes[j]["transition"], a, lambda: _scene_frame(j - 1, t),
                                  lambda: _scene_frame(j, t), j - 1, j, t)
                break
    if out is None:
        out = _scene_frame(i, t)
    dur = _JOB["duration"]
    fi, fo = _JOB.get("fade_in", FADE_IN), _JOB.get("fade_out", FADE_OUT)
    fade = min(1.0, t / fi if fi > 0 else 1.0, (dur - t) / fo if fo > 0 else 1.0)
    if fade < 1:
        out = Image.blend(_solid((0, 0, 0)), out, max(0.0, ease(fade)))
    return out.tobytes()


# ---------------------------------------------------------------------- main

def render(job: dict, audio_from: Path, out_path: Path, workers: Optional[int] = None,
           crf: int = 18, preset: str = "veryfast") -> Path:
    W, H, fps = job["W"], job["H"], job["fps"]
    total = int(round(job["duration"] * fps))
    workers = workers or int(os.environ.get("ENHANCER_WORKERS", max(1, (os.cpu_count() or 2))))
    cmd = [ffmpeg(), "-y", "-hide_banner", "-loglevel", "error",
           "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{W}x{H}", "-r", str(fps), "-i", "-",
           "-i", str(audio_from), "-map", "0:v:0", "-map", "1:a:0?",
           "-c:v", "libx264", "-preset", preset, "-crf", str(crf), "-pix_fmt", "yuv420p",
           "-c:a", "copy", "-t", f"{job['duration']:.3f}", "-movflags", "+faststart", str(out_path)]
    log.info("rendering %d frames at %dx%d with %d workers", total, W, H, workers)
    proc = subprocess.Popen(cmd, stdin=subprocess.PIPE)
    assert proc.stdin is not None
    step = max(1, total // 20)
    try:
        if workers <= 1:
            _init(job)
            it = map(_frame, range(total))
            for n, buf in enumerate(it):
                proc.stdin.write(buf)
                if n % step == 0:
                    log.info("  %d%%", 100 * n // total)
        else:
            with Pool(workers, initializer=_init, initargs=(job,)) as pool:
                for n, buf in enumerate(pool.imap(_frame, range(total), chunksize=24)):
                    proc.stdin.write(buf)
                    if n % step == 0:
                        log.info("  %d%%", 100 * n // total)
    finally:
        proc.stdin.close()
        code = proc.wait()
    if code != 0:
        raise RuntimeError(f"FFmpeg failed with exit code {code}")
    return out_path
