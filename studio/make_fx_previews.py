"""Make the small animated previews shown in the editor's transition / effect galleries.

python studio/make_fx_previews.py      (writes studio/assets/fx/t_<id>.gif and e_<id>.gif)
"""

from __future__ import annotations

import sys
import time
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from enhancer import fx  # noqa: E402

OUT = ROOT / "studio" / "assets" / "fx"
W, H = 240, 135


def _card(c1, c2, label: str, sun: bool) -> Image.Image:
    img = Image.new("RGB", (W, H))
    d = ImageDraw.Draw(img)
    for yy in range(H):
        k = yy / H
        d.line([(0, yy), (W, yy)], fill=tuple(int(c1[i] * (1 - k) + c2[i] * k) for i in range(3)))
    if sun:
        d.ellipse([150, 22, 196, 68], fill=(255, 225, 120))
        d.polygon([(0, 135), (70, 70), (130, 135)], fill=(40, 70, 60))
        d.polygon([(90, 135), (170, 85), (240, 135)], fill=(30, 55, 50))
    else:
        d.rectangle([30, 60, 90, 135], fill=(70, 40, 30))
        d.polygon([(25, 62), (60, 30), (95, 62)], fill=(140, 50, 40))
        d.ellipse([170, 20, 205, 55], fill=(240, 240, 255))
    try:
        f = ImageFont.truetype("arialbd.ttf", 40)
    except OSError:
        f = ImageFont.load_default()
    d.text((W - 48 if sun else 108, 78), label, fill=(255, 255, 255), font=f, stroke_width=3, stroke_fill=(0, 0, 0))
    return img


A_IMG = _card((60, 120, 200), (150, 200, 240), "A", True)
B_IMG = _card((40, 20, 60), (230, 120, 70), "B", False)


def _A(z: float = 1.0):
    return fx._zoom(A_IMG, z)


def _B(z: float = 1.0):
    return fx._zoom(B_IMG, z)


def transition_gif(kind: str) -> list[Image.Image]:
    frames = [A_IMG] * 4
    n = 16
    for k in range(n + 1):
        frames.append(fx.transition(kind, k / n, _A, _B, W, H, seed=3))
    frames += [B_IMG] * 5
    return frames


def effect_gif(kind: str) -> list[Image.Image]:
    eff = [{"id": kind, "strength": 0.8, "t0": 0.0, "t1": 2.0}]
    return [fx.apply_effects(A_IMG if kind not in ("night", "horror") else B_IMG, eff, k / 12, k)
            for k in range(24)]


def save(frames: list[Image.Image], path: Path) -> None:
    pal = [f.convert("P", palette=Image.ADAPTIVE, colors=96) for f in frames]
    pal[0].save(path, save_all=True, append_images=pal[1:], duration=70, loop=0, optimize=True)


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    t0 = time.time()
    for k in fx.TRANSITIONS:
        save(transition_gif(k), OUT / f"t_{k}.gif")
    for k in fx.EFFECTS:
        save(effect_gif(k), OUT / f"e_{k}.gif")
    print(f"{len(fx.TRANSITIONS)} transitions + {len(fx.EFFECTS)} effects in {time.time() - t0:.1f}s -> {OUT}")


if __name__ == "__main__":
    main()
