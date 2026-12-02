"""CapCut-style transitions and scene effects (pure code: Pillow + NumPy, no AI, no internet).

transition(kind, a, A, B, W, H)   a = 0..1 progress through the transition,
                                   A(z) / B(z) give the outgoing / incoming frame (z = extra zoom).
apply_effects(img, effects, t, W, H)   effects of one scene, each {"id", "strength", "t0", "t1"}.
"""

from __future__ import annotations

import math
from functools import lru_cache
from typing import Callable

import numpy as np
from PIL import Image, ImageChops, ImageDraw, ImageEnhance, ImageOps

# ------------------------------------------------------------------ catalogue (id -> label), grouped

TRANSITION_GROUPS: dict[str, dict[str, str]] = {
    "Basic": {
        "cut": "Cut (none)", "crossfade": "Mix", "dip_black": "Black fade", "flash": "White flash",
        "blur": "Blur", "dissolve": "Pixel dissolve",
    },
    "Slide": {
        "slide_left": "Push left", "slide_right": "Push right", "slide_up": "Push up", "slide_down": "Push down",
        "cover_left": "Cover left", "cover_right": "Cover right", "cover_up": "Cover up", "cover_down": "Cover down",
    },
    "Wipe": {
        "wipe": "Wipe right", "wipe_left": "Wipe left", "wipe_up": "Wipe up", "wipe_down": "Wipe down",
        "wipe_diag": "Diagonal wipe", "clock": "Clock wipe", "doors_open": "Doors open", "doors_close": "Doors close",
        "blinds": "Blinds", "tiles": "Tiles",
    },
    "Shape": {
        "circle": "Circle open", "circle_close": "Circle close", "diamond": "Diamond", "heart": "Heart",
        "star": "Star",
    },
    "Camera": {
        "zoom_through": "Zoom in", "zoom_out": "Zoom out", "whip": "Whip left", "whip_right": "Whip right",
        "spin": "Spin", "shake": "Shake", "squeeze": "Squeeze", "ripple": "Ripple",
    },
    "Glitch & light": {
        "glitch": "Glitch", "rgb_split": "RGB split", "pixelate": "Pixelate", "light_leak": "Light leak",
        "film_burn": "Film burn", "flash_black": "Strobe",
    },
}
TRANSITIONS: dict[str, str] = {k: v for g in TRANSITION_GROUPS.values() for k, v in g.items()}

EFFECT_GROUPS: dict[str, dict[str, str]] = {
    "Colour": {
        "bw": "Black & white", "sepia": "Sepia", "warm": "Warm", "cool": "Cool", "vivid": "Vivid",
        "horror": "Horror dark", "night": "Night blue", "red_alert": "Red alert", "negative": "Negative",
    },
    "Retro": {"vhs": "VHS", "film_grain": "Film grain", "old_film": "Old film", "static": "TV static"},
    "Glitch": {"glitch": "Glitch", "rgb_split": "RGB split", "pixelate": "Pixelate"},
    "Light": {
        "vignette": "Vignette", "spotlight": "Spotlight", "glow": "Dreamy glow", "light_leak": "Light leak",
        "strobe": "Strobe", "camera_flash": "Camera flash",
    },
    "Motion": {
        "earthquake": "Earthquake", "heartbeat": "Heartbeat", "wobble": "Wobble", "blur_in": "Blur in",
        "blur_out": "Blur out", "fade_in": "Fade in (black)", "fade_out": "Fade out (black)",
    },
    "Weather & frame": {"snow": "Snow", "rain": "Rain", "dust": "Floating dust", "letterbox": "Cinema bars"},
}
EFFECTS: dict[str, str] = {k: v for g in EFFECT_GROUPS.values() for k, v in g.items()}

# ------------------------------------------------------------------ small helpers


def _c(p: float) -> float:
    return 0.0 if p < 0 else 1.0 if p > 1 else p


def ease(p: float) -> float:
    return 0.5 - 0.5 * math.cos(math.pi * _c(p))


def ease_io3(p: float) -> float:
    p = _c(p)
    return 4 * p ** 3 if p < 0.5 else 1 - (-2 * p + 2) ** 3 / 2


@lru_cache(maxsize=8)
def _grid(W: int, H: int) -> tuple[np.ndarray, np.ndarray]:
    y, x = np.mgrid[0:H, 0:W].astype(np.float32)
    return x / max(1, W - 1), y / max(1, H - 1)        # 0..1


@lru_cache(maxsize=16)
def _solid(W: int, H: int, rgb: tuple) -> Image.Image:
    return Image.new("RGB", (W, H), rgb)


def _mask(m: np.ndarray) -> Image.Image:
    return Image.fromarray((np.clip(m, 0, 1) * 255).astype(np.uint8), "L")


def _reveal(A: Image.Image, B: Image.Image, m: np.ndarray) -> Image.Image:
    """m = 1 where the new scene shows."""
    return Image.composite(B, A, _mask(m))


def _edge(v: np.ndarray, e: float, soft: float = 0.03) -> np.ndarray:
    """1 where v < e (soft edge)."""
    return np.clip((e - v) / soft + 0.5, 0, 1)


def _shift(img: Image.Image, dx: int, dy: int) -> Image.Image:
    W, H = img.size
    out = Image.new("RGB", (W, H))
    out.paste(img, (int(dx), int(dy)))
    return out


def _zoom(img: Image.Image, z: float, cx: float = 0.5, cy: float = 0.5, dx: float = 0, dy: float = 0) -> Image.Image:
    """Zoom into the frame (z >= 1) around (cx, cy), optional pixel shift."""
    if z <= 1.0005 and not dx and not dy:
        return img
    W, H = img.size
    z = max(z, 1.0)
    vw, vh = W / z, H / z
    x0 = min(W - vw, max(0.0, cx * W - vw / 2 - dx / z))
    y0 = min(H - vh, max(0.0, cy * H - vh / 2 - dy / z))
    return img.resize((W, H), Image.BICUBIC, box=(x0, y0, x0 + vw, y0 + vh))


def _blur(img: Image.Image, k: float) -> Image.Image:
    """Fast blur: shrink and enlarge (k = 0..1)."""
    f = 1 + int(30 * _c(k))
    if f < 2:
        return img
    W, H = img.size
    return img.resize((max(4, W // f), max(4, H // f)), Image.BILINEAR).resize((W, H), Image.BILINEAR)


def _hblur(img: Image.Image, k: float) -> Image.Image:
    f = 1 + int(24 * _c(k))
    if f < 3:
        return img
    W, H = img.size
    return img.resize((max(8, W // f), H), Image.BILINEAR).resize((W, H), Image.BILINEAR)


def _pixelate(img: Image.Image, k: float) -> Image.Image:
    W, H = img.size
    size = 1 + int(_c(k) * W / 24)
    if size < 2:
        return img
    return img.resize((max(2, W // size), max(2, H // size)), Image.BILINEAR).resize((W, H), Image.NEAREST)


def _rgb_split(img: Image.Image, px: int) -> Image.Image:
    if abs(px) < 1:
        return img
    r, g, b = img.split()
    return Image.merge("RGB", (ImageChops.offset(r, px, 0), g, ImageChops.offset(b, -px, 0)))


def _glitch_slices(img: Image.Image, k: float, seed: int) -> Image.Image:
    rng = np.random.default_rng(seed)
    W, H = img.size
    a = np.asarray(img).copy()
    for _ in range(int(3 + 10 * k)):
        h = int(rng.integers(max(2, H // 60), max(3, H // 10)))
        y = int(rng.integers(0, max(1, H - h)))
        a[y:y + h] = np.roll(a[y:y + h], int(rng.integers(-1, 2) * k * W * rng.uniform(0.03, 0.15)), axis=1)
    out = Image.fromarray(a)
    return _rgb_split(out, int(k * W / 90 * (1 if seed % 2 else -1)))


def _gray(img: Image.Image) -> Image.Image:
    return ImageOps.grayscale(img).convert("RGB")


@lru_cache(maxsize=64)
def _lut(gain: tuple, bright: float) -> list[int]:
    return [min(255, int(v * g * bright)) for g in gain for v in range(256)]


def _tone(img: Image.Image, gain: tuple, sat: float = 1.0, bright: float = 1.0) -> Image.Image:
    """Saturation + per-channel gain, with lookup tables (fast)."""
    if sat != 1.0:
        img = ImageEnhance.Color(img).enhance(sat)
    return img.point(_lut(tuple(round(g, 3) for g in gain), round(bright, 3)))


@lru_cache(maxsize=4)
def _noise_bank(W: int, H: int) -> list[Image.Image]:
    rng = np.random.default_rng(7)
    out = []
    for _ in range(8):
        n = rng.normal(0, 1, (max(2, H // 2), max(2, W // 2))).astype(np.float32)
        img = Image.fromarray(np.clip(128 + 60 * n, 0, 255).astype(np.uint8), "L").resize((W, H), Image.BILINEAR)
        out.append(img.convert("RGB"))
    return out


@lru_cache(maxsize=8)
def _radial(W: int, H: int, cx: float = 0.5, cy: float = 0.5) -> np.ndarray:
    x, y = _grid(W, H)
    return np.sqrt(((x - cx) * W / H) ** 2 + (y - cy) ** 2).astype(np.float32)


@lru_cache(maxsize=4)
def _scanlines(W: int, H: int) -> Image.Image:
    row = np.where((np.arange(H) // 2) % 2 == 0, 255, 205).astype(np.uint8)
    return Image.fromarray(np.repeat(row[:, None], W, axis=1), "L").convert("RGB")


@lru_cache(maxsize=4)
def _leak(W: int, H: int) -> Image.Image:
    """A warm, soft light blob (twice as wide as the frame, so it can travel)."""
    x, y = _grid(2 * W, H)
    d = np.sqrt(((x - 0.5) * 2 * W / H) ** 2 + (y - 0.45) ** 2)
    k = np.clip(1 - d / 0.9, 0, 1) ** 1.6
    rgb = np.stack([255 * k, 150 * k + 40 * k ** 3, 60 * k ** 2], axis=2)
    return Image.fromarray(np.clip(rgb, 0, 255).astype(np.uint8))


def _screen(a: Image.Image, b: Image.Image, k: float = 1.0) -> Image.Image:
    s = ImageChops.screen(a, b)
    return s if k >= 1 else Image.blend(a, s, _c(k))


def _rotate(img: Image.Image, deg: float, z: float) -> Image.Image:
    return _zoom(img.rotate(deg, resample=Image.BILINEAR), z)


@lru_cache(maxsize=4)
def _tile_order(W: int, H: int) -> np.ndarray:
    cols, rows = 16, 9
    rng = np.random.default_rng(3)
    t = rng.uniform(0, 0.75, (rows, cols)).astype(np.float32)
    return np.asarray(Image.fromarray(t).resize((W, H), Image.NEAREST))


@lru_cache(maxsize=4)
def _dissolve_order(W: int, H: int) -> np.ndarray:
    rng = np.random.default_rng(5)
    t = rng.uniform(0, 1, (max(2, H // 6), max(2, W // 6))).astype(np.float32)
    return np.asarray(Image.fromarray(t).resize((W, H), Image.NEAREST))


@lru_cache(maxsize=4)
def _angle(W: int, H: int) -> np.ndarray:
    x, y = _grid(W, H)
    return ((np.arctan2(x - 0.5, -(y - 0.5) * H / W) / (2 * np.pi)) % 1.0).astype(np.float32)


@lru_cache(maxsize=4)
def _stripes(W: int, H: int) -> np.ndarray:
    _x, y = _grid(W, H)
    return ((y * 10) % 1.0).astype(np.float32)


def _heart(W: int, H: int, e: float) -> np.ndarray:
    """Computed at half size and enlarged (fast, soft edge)."""
    w2, h2 = max(2, W // 2), max(2, H // 2)
    m = _heart_small(w2, h2, e)
    return np.asarray(Image.fromarray((m * 255).astype(np.uint8), "L").resize((W, H), Image.BILINEAR),
                      np.float32) / 255


def _heart_small(W: int, H: int, e: float) -> np.ndarray:
    x, y = _grid(W, H)
    r = max(1e-3, e * 1.6)
    X = (x - 0.5) * W / H / r
    Y = -(y - 0.55) / r
    return (((X ** 2 + Y ** 2 - 1) ** 3 - X ** 2 * Y ** 3) <= 0).astype(np.float32)


def _star(W: int, H: int, e: float) -> Image.Image:
    m = Image.new("L", (W, H), 0)
    R = e * 1.25 * math.hypot(W, H)
    pts = []
    for k in range(10):
        ang = -math.pi / 2 + k * math.pi / 5
        rr = R if k % 2 == 0 else R * 0.45
        pts.append((W / 2 + rr * math.cos(ang), H / 2 + rr * math.sin(ang)))
    ImageDraw.Draw(m).polygon(pts, fill=255)
    return m


# ------------------------------------------------------------------ transitions

Frame = Callable[..., Image.Image]   # A(z=1.0) -> image


def transition(kind: str, a: float, A: Frame, B: Frame, W: int, H: int, seed: int = 0) -> Image.Image:
    e = ease(a)
    x, y = None, None
    if kind in ("wipe", "wipe_left", "wipe_up", "wipe_down", "wipe_diag", "clock", "doors_open", "doors_close",
                "blinds", "circle", "circle_close", "diamond"):
        x, y = _grid(W, H)
    if kind == "crossfade":
        return Image.blend(A(), B(), e)
    if kind in ("dip_black", "flash", "flash_black"):
        col = (255, 255, 255) if kind == "flash" else (0, 0, 0)
        if kind == "flash_black":   # quick double strobe
            k = int(a * 6) % 2
            return _solid(W, H, (255, 255, 255)) if k else (A() if a < 0.5 else B())
        return Image.blend(A(), _solid(W, H, col), ease(a * 2)) if a < 0.5 else \
            Image.blend(_solid(W, H, col), B(), ease(a * 2 - 1))
    if kind == "blur":
        k = math.sin(math.pi * a)
        return Image.blend(_blur(A(), k * 0.8), _blur(B(), k * 0.8), ease((a - 0.3) / 0.4))
    if kind == "dissolve":
        return _reveal(A(), B(), (_dissolve_order(W, H) < a * 1.02).astype(np.float32))
    if kind.startswith("slide_") or kind in ("whip", "whip_right"):
        d = {"slide_left": (-1, 0), "slide_right": (1, 0), "slide_up": (0, -1), "slide_down": (0, 1),
             "whip": (-1, 0), "whip_right": (1, 0)}[kind]
        ee = ease_io3(a) if kind.startswith("whip") else e
        out = Image.new("RGB", (W, H))
        out.paste(A(), (int(d[0] * ee * W), int(d[1] * ee * H)))
        out.paste(B(), (int(d[0] * (ee - 1) * W), int(d[1] * (ee - 1) * H)))
        return _hblur(out, math.sin(math.pi * a)) if kind.startswith("whip") else out
    if kind.startswith("cover_"):
        d = {"cover_left": (-1, 0), "cover_right": (1, 0), "cover_up": (0, -1), "cover_down": (0, 1)}[kind]
        out = A().copy()
        out.paste(B(), (int(-d[0] * (1 - e) * W), int(-d[1] * (1 - e) * H)))
        return out
    if kind == "wipe":
        return _reveal(A(), B(), _edge(x, -0.05 + 1.1 * e))
    if kind == "wipe_left":
        return _reveal(A(), B(), _edge(1 - x, -0.05 + 1.1 * e))
    if kind == "wipe_down":
        return _reveal(A(), B(), _edge(y, -0.05 + 1.1 * e))
    if kind == "wipe_up":
        return _reveal(A(), B(), _edge(1 - y, -0.05 + 1.1 * e))
    if kind == "wipe_diag":
        return _reveal(A(), B(), _edge((x + y) / 2, -0.05 + 1.1 * e))
    if kind == "clock":
        return _reveal(A(), B(), _edge(_angle(W, H), e * 1.02, 0.01))
    if kind == "doors_open":
        return _reveal(A(), B(), _edge(np.abs(x - 0.5) * 2, e * 1.05))
    if kind == "doors_close":
        return _reveal(A(), B(), _edge(1 - np.abs(x - 0.5) * 2, e * 1.05))
    if kind == "blinds":
        return _reveal(A(), B(), _edge(_stripes(W, H), e * 1.05, 0.05))
    if kind == "tiles":
        return _reveal(A(), B(), np.clip((a - _tile_order(W, H)) / 0.25, 0, 1))
    if kind == "circle":
        d = _radial(W, H)
        return _reveal(A(), B(), _edge(d, e * 1.05, 0.02))
    if kind == "circle_close":
        d = _radial(W, H)
        return _reveal(B(), A(), _edge(d, (1 - e) * 1.05, 0.02))
    if kind == "diamond":
        return _reveal(A(), B(), _edge(np.abs(x - 0.5) * W / H + np.abs(y - 0.5), e * 1.45, 0.02))
    if kind == "heart":
        return _reveal(A(), B(), _heart(W, H, e) if e < 0.98 else np.ones((H, W), np.float32))
    if kind == "star":
        return Image.composite(B(), A(), _star(W, H, e))
    if kind == "zoom_through":
        mix = ease((a - 0.3) / 0.4)
        za, zb = 1 + 0.6 * e * e, 1.35 - 0.35 * e
        if mix <= 0:
            return _blur(A(za), 0.15 * e)
        if mix >= 1:
            return B(zb)
        return Image.blend(_blur(A(za), 0.15 * e), B(zb), mix)
    if kind == "zoom_out":
        mix = ease((a - 0.2) / 0.4)
        zb = 1.5 - 0.5 * e
        if mix >= 1:
            return B(zb)
        return Image.blend(A(), _blur(B(zb), 0.2 * (1 - e)), mix)
    if kind == "spin":
        deg = 120 * ease_io3(a)
        if a < 0.5:
            return _hblur(_rotate(A(), -deg, 1 + 0.6 * math.sin(math.pi * a)), math.sin(math.pi * a) * 0.6)
        return _hblur(_rotate(B(), 120 - deg, 1 + 0.6 * math.sin(math.pi * a)), math.sin(math.pi * a) * 0.6)
    if kind == "shake":
        k = math.sin(math.pi * a)
        dx = k * W * 0.04 * math.sin(a * 55)
        dy = k * H * 0.04 * math.cos(a * 47)
        return _zoom(A() if a < 0.5 else B(), 1 + 0.1 * k, dx=dx, dy=dy)
    if kind == "squeeze":
        out = B().copy()
        if e < 1:
            w = max(1, int(W * (1 - e)))
            out.paste(A().resize((w, H), Image.BILINEAR), ((W - w) // 2, 0))
        return out
    if kind == "ripple":
        k = math.sin(math.pi * a)
        img = Image.blend(A(), B(), ease((a - 0.35) / 0.3))
        if k < 0.02:
            return img
        arr = np.asarray(img)
        rows = np.arange(H)
        shifts = (k * W * 0.03 * np.sin(rows / H * 18 * np.pi + a * 20)).astype(int)
        idx = (np.arange(W)[None, :] - shifts[:, None]) % W
        return Image.fromarray(arr[rows[:, None], idx])
    if kind == "glitch":
        k = math.sin(math.pi * a)
        img = A() if a < 0.5 else B()
        return _glitch_slices(img, k, seed + int(a * 20)) if k > 0.1 else img
    if kind == "rgb_split":
        k = math.sin(math.pi * a)
        return _rgb_split(Image.blend(A(), B(), ease((a - 0.4) / 0.2)), int(k * W / 40))
    if kind == "pixelate":
        k = math.sin(math.pi * a)
        return _pixelate(A() if a < 0.5 else B(), k)
    if kind in ("light_leak", "film_burn"):
        k = math.sin(math.pi * a)
        base = Image.blend(A(), B(), ease((a - 0.4) / 0.2))
        leak = _leak(W, H).crop((int((1 - a) * W), 0, int((1 - a) * W) + W, H))
        if kind == "film_burn":
            leak = _tone(leak, (1.2, 0.8, 0.5))
            out = _screen(base, leak, 1.0)
            return Image.blend(out, _solid(W, H, (255, 236, 200)), max(0.0, k - 0.55) * 1.6)
        return _screen(base, leak, k * 1.3)
    return B() if a >= 0.5 else A()


# ------------------------------------------------------------------ scene effects


def apply_effects(img: Image.Image, effects: list[dict], t: float, frame_no: int = 0) -> Image.Image:
    if not effects:
        return img
    W, H = img.size
    for ef in effects:
        t0, t1 = float(ef.get("t0", -1e9)), float(ef.get("t1", 1e9))
        if not (t0 <= t < t1):
            continue
        s = _c(float(ef.get("strength", 0.6)))
        if s <= 0:
            continue
        img = _effect(ef["id"], img, s, t, t - t0, t1 - t, W, H, frame_no)
    return img


def _effect(kind: str, img: Image.Image, s: float, t: float, since: float, left: float, W: int, H: int,
            n: int) -> Image.Image:
    if kind == "bw":
        return Image.blend(img, _gray(img), s)
    if kind == "sepia":
        return Image.blend(img, _tone(_gray(img), (1.07, 0.92, 0.72)), s)
    if kind == "warm":
        return Image.blend(img, _tone(img, (1.08, 1.0, 0.86), 1.08), s)
    if kind == "cool":
        return Image.blend(img, _tone(img, (0.9, 1.0, 1.12), 0.95), s)
    if kind == "vivid":
        return Image.blend(img, _tone(img, (1, 1, 1), 1.35, 1.02), s)
    if kind == "horror":
        out = _tone(img, (0.95, 1.0, 1.05), 0.45, 0.78)
        out = ImageChops.multiply(out, _vig_img(W, H, 0.6))
        return Image.blend(img, out, s)
    if kind == "night":
        return Image.blend(img, _tone(img, (0.6, 0.75, 1.15), 0.5, 0.7), s)
    if kind == "red_alert":
        k = 0.5 + 0.5 * math.sin(t * 2 * math.pi * 1.2)
        return Image.blend(img, _tone(img, (1.25, 0.55, 0.55), 0.7), s * (0.35 + 0.5 * k))
    if kind == "negative":
        return Image.blend(img, ImageChops.invert(img), s)
    if kind == "film_grain":
        nz = _noise_bank(W, H)[n % 8]
        return ImageChops.overlay(img, Image.blend(_solid(W, H, (128, 128, 128)), nz, 0.25 + 0.5 * s))
    if kind == "old_film":
        out = _tone(_gray(img), (1.05, 0.95, 0.78))
        nz = _noise_bank(W, H)[n % 8]
        out = ImageChops.overlay(out, Image.blend(_solid(W, H, (128, 128, 128)), nz, 0.6))
        flick = 1.0 + 0.06 * math.sin(n * 2.7) + 0.04 * math.sin(n * 7.1)
        out = _tone(out, (flick, flick, flick))
        rng = np.random.default_rng(n // 2)
        d = ImageDraw.Draw(out)
        for _ in range(int(rng.integers(0, 3))):
            xx = int(rng.integers(0, W))
            d.line([(xx, 0), (xx + int(rng.integers(-8, 8)), H)], fill=(235, 225, 200), width=1)
        out = ImageChops.multiply(out, _vig_img(W, H, 0.45))
        return Image.blend(img, out, s)
    if kind == "vhs":
        out = _rgb_split(img, max(1, int(W / 400 * (1 + 2 * s))))
        out = ImageChops.multiply(out, _scanlines(W, H))
        band = int((t * 0.35 % 1.0) * H)
        arr = np.asarray(out).copy()
        hh = max(2, H // 25)
        arr[band:band + hh] = np.roll(arr[band:band + hh], int(W * 0.015 * s), axis=1)
        out = Image.fromarray(arr)
        out = ImageChops.overlay(out, Image.blend(_solid(W, H, (128, 128, 128)), _noise_bank(W, H)[n % 8], 0.3))
        return Image.blend(img, _tone(out, (1.02, 0.98, 1.04), 1.15), s)
    if kind == "static":
        nz = _noise_bank(W, H)[n % 8]
        out = ImageChops.multiply(Image.blend(img, _gray(nz), 0.35), _scanlines(W, H))
        return Image.blend(img, out, s)
    if kind == "glitch":
        burst = (math.sin(t * 7.3) + math.sin(t * 3.1 + 1)) > 1.1
        return _glitch_slices(img, s, n) if burst else _rgb_split(img, int(s * W / 400))
    if kind == "rgb_split":
        return _rgb_split(img, int(s * W / 120 * (0.6 + 0.4 * math.sin(t * 4))))
    if kind == "pixelate":
        return _pixelate(img, s * 0.5)
    if kind == "vignette":
        return ImageChops.multiply(img, _vig_img(W, H, 0.25 + 0.5 * s))
    if kind == "spotlight":
        d = _radial(W, H)
        m = np.clip(1 - (d - 0.25) / 0.35, 0, 1) * s + (1 - s)
        lit = Image.fromarray((np.clip(0.18 + 0.82 * m, 0, 1) * 255).astype(np.uint8), "L").convert("RGB")
        return ImageChops.multiply(img, lit)
    if kind == "glow":
        return _screen(img, _blur(img, 0.35), 0.55 * s)
    if kind == "light_leak":
        off = int(((t * 0.12) % 1.0) * W)
        leak = _leak(W, H).crop((off, 0, off + W, H))
        return _screen(img, leak, 0.7 * s)
    if kind == "strobe":
        on = (t * 4) % 1.0 < 0.18
        return Image.blend(img, _solid(W, H, (255, 255, 255)), 0.75 * s) if on else img
    if kind == "camera_flash":
        k = max(0.0, 1 - since / 0.5)
        return Image.blend(img, _solid(W, H, (255, 255, 255)), k * s) if k > 0 else img
    if kind == "earthquake":
        k = s * (0.6 + 0.4 * math.sin(t * 1.3))
        dx = k * W * 0.025 * (math.sin(t * 41) + 0.6 * math.sin(t * 73 + 1))
        dy = k * H * 0.025 * (math.cos(t * 37) + 0.6 * math.sin(t * 61 + 2))
        return _zoom(img, 1 + 0.07 * s, dx=dx, dy=dy)
    if kind == "heartbeat":
        ph = (t * 1.15) % 1.0
        beat = math.exp(-((ph - 0.08) / 0.05) ** 2) + 0.7 * math.exp(-((ph - 0.28) / 0.05) ** 2)
        return _zoom(img, 1 + 0.06 * s * beat)
    if kind == "wobble":
        return _rotate(img, 2.5 * s * math.sin(t * 2.2), 1 + 0.06 * s)
    if kind == "blur_in":
        k = 1 - _c(since / 1.0)
        return _blur(img, 0.6 * s * k) if k > 0 else img
    if kind == "blur_out":
        k = 1 - _c(left / 1.0)
        return _blur(img, 0.6 * s * k) if k > 0 else img
    if kind == "fade_in":
        k = 1 - _c(since / (0.3 + 1.2 * s))
        return Image.blend(img, _solid(W, H, (0, 0, 0)), k) if k > 0 else img
    if kind == "fade_out":
        k = 1 - _c(left / (0.3 + 1.2 * s))
        return Image.blend(img, _solid(W, H, (0, 0, 0)), k) if k > 0 else img
    if kind in ("snow", "rain", "dust"):
        return _particles(kind, img, s, t, W, H)
    if kind == "letterbox":
        bar = int(H * (0.06 + 0.07 * s))
        out = img.copy()
        d = ImageDraw.Draw(out)
        d.rectangle([0, 0, W, bar], fill=(0, 0, 0))
        d.rectangle([0, H - bar, W, H], fill=(0, 0, 0))
        return out
    return img


@lru_cache(maxsize=8)
def _vig_img(W: int, H: int, strength: float) -> Image.Image:
    d = _radial(W, H) / math.hypot(0.5 * W / H, 0.5)
    m = (1.0 - strength * np.clip((d - 0.35) / 0.65, 0, 1) ** 1.6) * 255
    return Image.fromarray(m.astype(np.uint8), "L").convert("RGB")


@lru_cache(maxsize=6)
def _seeds(kind: str, count: int) -> np.ndarray:
    rng = np.random.default_rng({"snow": 1, "rain": 2, "dust": 3}[kind])
    return rng.uniform(0, 1, (count, 4)).astype(np.float32)   # x, y, speed, size


def _particles(kind: str, img: Image.Image, s: float, t: float, W: int, H: int) -> Image.Image:
    count = {"snow": 220, "rain": 260, "dust": 70}[kind]
    pts = _seeds(kind, count)[: max(8, int(count * s))]
    out = img.copy()
    d = ImageDraw.Draw(out, "RGBA")   # draws with transparency straight onto the frame
    u = H / 1080
    for x0, y0, sp, sz in pts:
        if kind == "snow":
            yy = ((y0 + t * (0.05 + 0.12 * sp)) % 1.0) * H
            xx = (x0 * W + 18 * u * math.sin(t * (0.6 + sp) + x0 * 20)) % W
            r = (1.5 + 3.5 * sz) * u
            d.ellipse([xx - r, yy - r, xx + r, yy + r], fill=(255, 255, 255, int(150 + 90 * sz)))
        elif kind == "rain":
            yy = ((y0 + t * (1.2 + 1.0 * sp)) % 1.0) * H
            xx = ((x0 + 0.08 * (y0 + t * (1.2 + sp))) % 1.0) * W
            ln = (18 + 26 * sz) * u
            d.line([(xx, yy), (xx - ln * 0.25, yy + ln)], fill=(200, 210, 230, int(90 + 70 * sz)), width=max(1, int(u * 1.5)))
        else:
            yy = ((y0 - t * (0.01 + 0.02 * sp)) % 1.0) * H
            xx = (x0 * W + 30 * u * math.sin(t * 0.4 * (1 + sp) + x0 * 9)) % W
            r = (1.5 + 2.5 * sz) * u
            a = int(60 + 120 * (0.5 + 0.5 * math.sin(t * (1 + sp * 2) + y0 * 30)))
            d.ellipse([xx - r, yy - r, xx + r, yy + r], fill=(255, 240, 210, a))
    if kind == "rain":
        out = _tone(out, (0.92, 0.95, 1.02), 0.9, 0.9)
    return out
