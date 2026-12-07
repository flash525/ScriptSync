"""Sound effects and background sounds for the editor.

Two free sources, both safe to use in videos:
  1. Cinematic sounds made by code here (whooshes, riser, boom, heartbeat, drone ...) — our own, no licence.
  2. The local audio library that came with the stickman-video skill (890 files, CC0 / CC-BY, with a
     catalogue). CC-BY items need a credit line — the export writes credits.txt automatically.

mix(base_audio, placements, duration, out)  puts all sounds on top of the voice-over with FFmpeg.
"""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
import wave
from functools import lru_cache
from pathlib import Path
from typing import Optional

import numpy as np

from .util import ffmpeg

ROOT = Path(__file__).resolve().parents[1]
SYNTH_DIR = ROOT / "studio" / "assets" / "sfx"
_OWN_LIB = Path(r"E:\youtube automation project\.claude\skills\directing-stickman-videos\assets\b-audio-library")
# optional extra sound library (catalog.json); without it the built-in cinematic sounds are used
LIBRARY = Path(os.environ.get("SCRIPTSYNC_SOUND_LIB") or (_OWN_LIB if _OWN_LIB.exists()
                                                          else Path(__file__).resolve().parents[1] / "sound-library"))
SR = 44100
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)

GROUPS = ["Whoosh & transitions", "Cinematic & horror", "Impacts & hits", "Background ambience",
          "Background music", "Foley (doors, steps, paper…)", "UI, pops & digital", "Comedy & animals",
          "Musical stingers", "Other"]
LOOP_GROUPS = {"Background ambience", "Background music"}

# ------------------------------------------------------------------ sounds made by code


def _noise(n: int, seed: int) -> np.ndarray:
    return np.random.default_rng(seed).standard_normal(n).astype(np.float32)


def _band(x: np.ndarray, lo: float, hi: float) -> np.ndarray:
    """Simple band-pass with an FFT mask (good enough for noise shaping)."""
    X = np.fft.rfft(x)
    f = np.fft.rfftfreq(x.size, 1 / SR)
    X *= ((f >= lo) & (f <= hi)).astype(np.float32)
    return np.fft.irfft(X, x.size).astype(np.float32)


def _sweep_noise(dur: float, f0: float, f1: float, seed: int, width: float = 0.6) -> np.ndarray:
    """Noise whose centre frequency moves from f0 to f1 (block-wise band-pass)."""
    n = int(dur * SR)
    out = np.zeros(n, np.float32)
    blk = 2048
    src = _noise(n + blk * 2, seed)
    win = np.hanning(blk * 2).astype(np.float32)
    for k, s in enumerate(range(0, n, blk)):
        p = s / max(1, n)
        fc = f0 * (f1 / f0) ** p
        seg = _band(src[s:s + blk * 2], fc * (1 - width), fc * (1 + width)) * win
        e = min(n, s + blk * 2)
        out[s:e] += seg[: e - s]
    return out


def _env(n: int, attack: float, release: float, shape: float = 2.0) -> np.ndarray:
    t = np.linspace(0, 1, n, dtype=np.float32)
    a = np.clip(t / max(1e-3, attack), 0, 1) ** shape
    r = np.clip((1 - t) / max(1e-3, release), 0, 1) ** shape
    return a * r


def _norm(x: np.ndarray, peak: float = 0.89) -> np.ndarray:
    m = float(np.max(np.abs(x))) or 1.0
    return (x / m * peak).astype(np.float32)


def _sine(freq, dur: float) -> np.ndarray:
    n = int(dur * SR)
    f = np.full(n, freq, np.float32) if np.isscalar(freq) else np.asarray(freq, np.float32)
    return np.sin(2 * np.pi * np.cumsum(f) / SR).astype(np.float32)


def _synth_all() -> dict[str, tuple[str, np.ndarray]]:
    S: dict[str, tuple[str, np.ndarray]] = {}
    n = lambda d: int(d * SR)  # noqa: E731
    # whooshes (transitions)
    x = _sweep_noise(0.9, 300, 2600, 1) * _env(n(0.9), 0.55, 0.45, 1.6)
    S["whoosh-soft"] = ("Whoosh (soft)", _norm(x, 0.7))
    x = _sweep_noise(0.6, 500, 4000, 2, 0.5) * _env(n(0.6), 0.6, 0.3, 2.2)
    S["whoosh-fast"] = ("Whoosh (fast swipe)", _norm(x, 0.8))
    x = _sweep_noise(1.4, 90, 900, 3, 0.7) * _env(n(1.4), 0.6, 0.4, 1.4)
    x += 0.35 * _sine(np.linspace(55, 90, n(1.4)), 1.4) * _env(n(1.4), 0.6, 0.4)
    S["whoosh-deep"] = ("Whoosh (deep)", _norm(x, 0.85))
    x = _sweep_noise(1.6, 200, 6000, 4, 0.5) * _env(n(1.6), 0.95, 0.06, 2.5)
    S["swell-reverse"] = ("Reverse swell", _norm(x, 0.8))
    x = _sweep_noise(0.35, 1500, 7000, 5, 0.4) * _env(n(0.35), 0.3, 0.6, 1.5)
    S["swish-short"] = ("Swish (short)", _norm(x, 0.7))
    # cinematic / horror
    d = 3.5
    x = _sweep_noise(d, 150, 5000, 6, 0.4) * _env(n(d), 0.97, 0.03, 2.2)
    x += 0.5 * _sine(np.geomspace(80, 700, n(d)), d) * _env(n(d), 0.97, 0.03, 2.5)
    S["riser"] = ("Riser (tension build)", _norm(x, 0.85))
    d = 2.8
    t = np.linspace(0, d, n(d), dtype=np.float32)
    x = _sine(55 * np.exp(-t * 0.7) + 28, d) * np.exp(-t * 1.7)
    x += 0.4 * _band(_noise(n(d), 7), 30, 400) * np.exp(-t * 6)
    S["boom"] = ("Boom (cinematic hit)", _norm(np.tanh(2.2 * x), 0.95))
    d = 3.2
    t = np.linspace(0, d, n(d), dtype=np.float32)
    saw = sum(np.sin(2 * np.pi * f * k * t) / k for f in (41.2, 61.7, 82.4) for k in range(1, 9))
    x = np.tanh(1.8 * saw) * (np.exp(-t * 0.9) * np.clip(t / 0.03, 0, 1))
    S["braam"] = ("Braam (trailer horn)", _norm(x, 0.9))
    d = 1.0
    t = np.linspace(0, d, n(d), dtype=np.float32)
    thump = lambda t0, a: a * np.sin(2 * np.pi * 52 * (t - t0)) * np.exp(-np.clip(t - t0, 0, None) * 18) * (t >= t0)  # noqa: E731
    x = thump(0.0, 1.0) + thump(0.24, 0.75)
    S["heartbeat"] = ("Heartbeat (loops)", _norm(x.astype(np.float32), 0.9))
    d = 16.0
    t = np.linspace(0, d, n(d), dtype=np.float32)
    lfo = 0.6 + 0.4 * np.sin(2 * np.pi * t / d * 2)
    x = sum(np.sin(2 * np.pi * f * t + p) for f, p in ((49, 0), (49.6, 1), (73.4, 2), (98.3, 0.5))) * lfo
    x += 0.5 * _band(_noise(n(d), 8), 200, 900) * (0.5 + 0.5 * np.sin(2 * np.pi * t / d * 3 + 1))
    x *= np.clip(np.minimum(t, d - t) / 0.5, 0, 1)
    S["horror-drone"] = ("Horror drone (loops)", _norm(x.astype(np.float32), 0.6))
    d = 1.2
    x = np.zeros(n(d), np.float32)
    rng = np.random.default_rng(9)
    for _ in range(14):
        s = int(rng.integers(0, n(d) - 3000))
        ln = int(rng.integers(300, 3000))
        f = float(rng.uniform(120, 2400))
        x[s:s + ln] += np.sign(np.sin(2 * np.pi * f * np.arange(ln) / SR)) * rng.uniform(0.3, 1)
    S["glitch"] = ("Digital glitch", _norm(x, 0.6))
    d = 6.0
    x = _band(_noise(n(d), 10), 400, 9000) * (0.85 + 0.15 * np.sin(np.linspace(0, 60, n(d))))
    x *= np.clip(np.minimum(np.arange(n(d)), n(d) - np.arange(n(d))) / 2000, 0, 1)
    S["tv-static"] = ("TV static (loops)", _norm(x.astype(np.float32), 0.35))
    d = 2.0
    x = np.zeros(n(d), np.float32)
    for k in range(4):
        s = int(k * 0.5 * SR)
        cl = _band(_noise(900, 11 + k), 2000, 8000) * np.exp(-np.arange(900) / 120)
        x[s:s + 900] += cl * (1.0 if k % 2 == 0 else 0.7)
    S["clock-tick"] = ("Clock ticking (loops)", _norm(x, 0.7))
    x = np.zeros(n(0.35), np.float32)
    for s, a in ((0, 1.0), (int(0.09 * SR), 0.8)):
        cl = _band(_noise(2500, 20 + s), 800, 9000) * np.exp(-np.arange(2500) / 300) * a
        x[s:s + 2500] += cl
    S["camera-shutter"] = ("Camera shutter", _norm(x, 0.8))
    d = 4.0
    t = np.linspace(0, d, n(d), dtype=np.float32)
    x = _band(_noise(n(d), 30), 25, 140) * (0.4 + 0.6 * np.exp(-t * 0.8)) + 0.6 * _sine(np.full(n(d), 31.0), d) * np.exp(-t * 0.6)
    x *= np.clip(t / 0.05, 0, 1)
    S["thunder-rumble"] = ("Low rumble / thunder", _norm(x.astype(np.float32), 0.9))
    d = 2.2
    t = np.linspace(0, d, n(d), dtype=np.float32)
    x = sum(np.sin(2 * np.pi * f * t) * np.exp(-t * 1.8) for f in (880, 1320.5, 1760.7))
    S["ding-reveal"] = ("Reveal shimmer (ding)", _norm(x.astype(np.float32), 0.5))
    return S


def _write_wav(path: Path, x: np.ndarray) -> None:
    data = (np.clip(x, -1, 1) * 32767).astype(np.int16)
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(SR)
        w.writeframes(data.tobytes())


SYNTH_GROUP = {"riser": "Cinematic & horror", "boom": "Impacts & hits", "braam": "Cinematic & horror",
               "heartbeat": "Cinematic & horror", "horror-drone": "Background ambience",
               "glitch": "Cinematic & horror", "tv-static": "Background ambience", "clock-tick": "Background ambience",
               "camera-shutter": "Foley (doors, steps, paper…)", "thunder-rumble": "Cinematic & horror",
               "ding-reveal": "Cinematic & horror"}


def ensure_synth() -> list[dict]:
    SYNTH_DIR.mkdir(parents=True, exist_ok=True)
    index = SYNTH_DIR / "index.json"
    if index.exists():
        items = json.loads(index.read_text(encoding="utf-8"))
        if all((SYNTH_DIR / f"{it['id'][4:]}.wav").exists() for it in items):
            return items
    items = []
    for key, (title, x) in _synth_all().items():
        _write_wav(SYNTH_DIR / f"{key}.wav", x)
        items.append({"id": f"syn-{key}", "title": title, "group": SYNTH_GROUP.get(key, "Whoosh & transitions"),
                      "duration": round(x.size / SR, 2), "license": "own (made by code)", "credit": ""})
    index.write_text(json.dumps(items, indent=1), encoding="utf-8")
    return items


# ------------------------------------------------------------------ the catalogue


def _group(a: dict) -> str:
    k, c = a["kind"], a["category"]
    if k == "music":
        return "Background music"
    if k == "stinger":
        return "Musical stingers"
    if k == "transition":
        return "Whoosh & transitions"
    if "ambience" in c or c in ("weather-rain", "weather-storm", "fire", "nature-birds", "nature-stream",
                                "crowd-applause", "crowd-shouting"):
        return "Background ambience"
    if c in ("impact", "blade-action", "metal-prop", "stone-foley"):
        return "Impacts & hits"
    if c in ("weather-thunder", "record-scratch"):
        return "Cinematic & horror"
    if c.startswith(("comedy", "animal")):
        return "Comedy & animals"
    if c in ("ui-feedback", "digital-game", "bubble-pop", "switch-foley", "phone-foley"):
        return "UI, pops & digital"
    if any(w in c for w in ("door", "foot", "paper", "keys", "kitchen", "cloth", "glass", "money", "plastic",
                            "wood", "metal", "drinking", "velcro", "object", "household", "camera", "foliage",
                            "horse", "vehicle", "slime", "water-splash")):
        return "Foley (doors, steps, paper…)"
    return "Other"


@lru_cache(maxsize=1)
def catalog() -> tuple[dict, ...]:
    """Every sound: id, title, group, path, duration, licence, credit (text needed for CC-BY)."""
    items = []
    for it in ensure_synth():
        items.append({**it, "path": str(SYNTH_DIR / f"{it['id'][4:]}.wav"), "source": "made by code"})
    cat = LIBRARY / "catalog.json"
    if cat.exists():
        for a in json.loads(cat.read_text(encoding="utf-8")).get("assets", []):
            p = LIBRARY / a["path"]
            if not p.exists():
                continue
            lic = a.get("license", {})
            items.append({"id": a["id"], "title": a["title"], "group": _group(a), "path": str(p),
                          "duration": round(float(a.get("duration", 0)), 2), "license": lic.get("id", "?"),
                          "credit": lic.get("attribution", "") if lic.get("attribution_required") else "",
                          "source": a.get("author", ""), "tags": a.get("tags", [])})
    return tuple(items)


def by_id(sid: str) -> Optional[dict]:
    return next((x for x in catalog() if x["id"] == sid), None)


def in_group(group: str, query: str = "") -> list[dict]:
    q = query.lower().strip()
    out = [x for x in catalog() if x["group"] == group]
    if q:
        out = [x for x in out if q in x["title"].lower() or any(q in str(t).lower() for t in x.get("tags", []))]
    return sorted(out, key=lambda x: (not x["id"].startswith("syn-"), x["title"].lower()))


# ------------------------------------------------------------------ mixing


def mix(base_audio: Path, placements: list[dict], duration: float, out: Path) -> Path:
    """placements: {"path", "start", "volume" (0..2), "length" (seconds or None = whole file; longer than the
    file = loop), "fade_in", "fade_out"}. The voice-over stays at full volume; sounds go on top."""
    places = [p for p in placements if p.get("path") and Path(p["path"]).exists() and p["start"] < duration]
    if not places:
        return base_audio
    uniq = list(dict.fromkeys(p["path"] for p in places))
    inputs = ["-i", str(base_audio)]
    for u in uniq:
        inputs += ["-i", u]
    uses: dict[str, list[int]] = {u: [] for u in uniq}
    for k, p in enumerate(places):
        uses[p["path"]].append(k)
    lines = []
    labels = {}
    for ui, u in enumerate(uniq, 1):
        ks = uses[u]
        names = [f"s{k}" for k in ks]
        lines.append(f"[{ui}:a]aformat=sample_rates=44100:channel_layouts=stereo,asplit={len(ks)}"
                     + "".join(f"[{n}]" for n in names) if len(ks) > 1 else
                     f"[{ui}:a]aformat=sample_rates=44100:channel_layouts=stereo[{names[0]}]")
        labels.update({k: n for k, n in zip(ks, names)})
    for k, p in enumerate(places):
        src = labels[k]
        length = p.get("length")
        chain = []
        if length:
            length = min(float(length), duration - p["start"])
            chain.append("aloop=loop=-1:size=2147483647")
            chain.append(f"atrim=0:{length:.3f}")
            chain.append("asetpts=PTS-STARTPTS")
            fi, fo = float(p.get("fade_in", 0.5)), float(p.get("fade_out", 1.0))
            if fi > 0:
                chain.append(f"afade=t=in:d={fi:.2f}")
            if fo > 0 and length > fo:
                chain.append(f"afade=t=out:st={length - fo:.3f}:d={fo:.2f}")
        chain.append(f"volume={float(p.get('volume', 1.0)):.3f}")
        ms = max(0, int(round(p["start"] * 1000)))
        chain.append(f"adelay={ms}|{ms}")
        lines.append(f"[{src}]" + ",".join(chain) + f"[m{k}]")
    lines.append("[0:a]aformat=sample_rates=44100:channel_layouts=stereo[v]")
    lines.append("[v]" + "".join(f"[m{k}]" for k in range(len(places)))
                 + f"amix=inputs={len(places) + 1}:duration=first:normalize=0,alimiter=limit=0.95[out]")
    out.parent.mkdir(parents=True, exist_ok=True)
    script = out.with_suffix(".filter.txt")
    script.write_text(";\n".join(lines), encoding="utf-8")
    subprocess.run([ffmpeg(), "-v", "error", "-y", *inputs, "-/filter_complex", str(script),
                    "-map", "[out]", "-t", f"{duration:.3f}", "-c:a", "aac", "-b:a", "192k", str(out)],
                   check=True, creationflags=NO_WINDOW)
    return out


def placements_key(placements: list[dict], base: Path) -> str:
    raw = json.dumps([placements, str(base), base.stat().st_mtime if base.exists() else 0], sort_keys=True)
    return hashlib.sha1(raw.encode()).hexdigest()[:12]


def credits_text(sound_ids: list[str]) -> str:
    lines = []
    for sid in dict.fromkeys(sound_ids):
        it = by_id(sid)
        if it and it.get("credit"):
            lines.append(it["credit"].strip())
    return "\n\n".join(lines)


