"""Make a voice-over from the script with free Microsoft Edge neural voices.

Each script part is spoken separately and joined with a short natural pause, so the
pictures later line up cleanly with the parts.
"""

from __future__ import annotations

import asyncio
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Callable, Optional

import edge_tts

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

# label -> (edge voice, language code for speech-to-text, whisper model, language label)
VOICES = {
    "🇺🇸 Christopher — deep, storyteller (male)": ("en-US-ChristopherNeural", "en", "small.en", "English"),
    "🇺🇸 Andrew — warm, natural (male)": ("en-US-AndrewNeural", "en", "small.en", "English"),
    "🇺🇸 Brian — calm, friendly (male)": ("en-US-BrianNeural", "en", "small.en", "English"),
    "🇺🇸 Guy — clear, newsy (male)": ("en-US-GuyNeural", "en", "small.en", "English"),
    "🇬🇧 Ryan — British (male)": ("en-GB-RyanNeural", "en", "small.en", "English"),
    "🇺🇸 Ava — expressive (female)": ("en-US-AvaNeural", "en", "small.en", "English"),
    "🇺🇸 Emma — bright (female)": ("en-US-EmmaNeural", "en", "small.en", "English"),
    "🇺🇸 Aria — confident (female)": ("en-US-AriaNeural", "en", "small.en", "English"),
    "🇺🇸 Jenny — soft (female)": ("en-US-JennyNeural", "en", "small.en", "English"),
    "🇬🇧 Sonia — British (female)": ("en-GB-SoniaNeural", "en", "small.en", "English"),
    "🇵🇰 Asad — Urdu (male)": ("ur-PK-AsadNeural", "ur", "small", "Urdu"),
    "🇵🇰 Uzma — Urdu (female)": ("ur-PK-UzmaNeural", "ur", "small", "Urdu"),
    "🇮🇳 Madhur — Hindi (male)": ("hi-IN-MadhurNeural", "hi", "small", "Hindi"),
    "🇮🇳 Swara — Hindi (female)": ("hi-IN-SwaraNeural", "hi", "small", "Hindi"),
}
DEFAULT_VOICE = next(iter(VOICES))


def _ffmpeg() -> str:
    from enhancer.util import ffmpeg
    return ffmpeg()


def _pct(v: int) -> str:
    return f"{'+' if v >= 0 else ''}{int(v)}%"


def _hz(v: int) -> str:
    return f"{'+' if v >= 0 else ''}{int(v)}Hz"


async def _say(text: str, voice: str, rate: int, pitch: int, out: Path) -> None:
    await edge_tts.Communicate(text, voice, rate=_pct(rate), pitch=_hz(pitch)).save(str(out))


def say(text: str, voice: str, rate: int = 0, pitch: int = 0, out: Optional[Path] = None, tries: int = 4) -> Path:
    """Speak one piece of text to an mp3 (retries — the free service sometimes hiccups)."""
    out = out or Path(tempfile.mkstemp(suffix=".mp3", dir=r"E:\tools\tmp")[1])
    for k in range(tries):
        try:
            asyncio.run(_say(text, voice, rate, pitch, out))
            if out.exists() and out.stat().st_size > 1000:
                return out
        except Exception:  # noqa: BLE001
            if k == tries - 1:
                raise
        time.sleep(2 + 3 * k)
    raise RuntimeError("the voice service returned no audio")


def script_parts(script: Path) -> list[str]:
    from scriptsync.config import Config
    from scriptsync.script_parser import parse_script
    c = Config()
    return [p.text for p in parse_script(script, c.parts_mode, c.separator, c.heading_regex)]


def make_voiceover(script: Path, out_mp3: Path, voice: str, rate: int = 0, pitch: int = 0, gap: float = 0.55,
                   progress: Optional[Callable[[int, int], None]] = None) -> Path:
    parts = [t for t in script_parts(script) if t.strip()]
    if not parts:
        raise RuntimeError("the script has no text to read")
    work = out_mp3.parent / "_tts"
    work.mkdir(parents=True, exist_ok=True)
    files = []
    for i, text in enumerate(parts, 1):
        f = work / f"part_{i:03d}.mp3"
        say(text, voice, rate, pitch, f)
        files.append(f)
        if progress:
            progress(i, len(parts))
    # join: part, pause, part, pause ... (re-encoded once so the joins are seamless)
    inputs, chains = [], []
    for k, f in enumerate(files):
        inputs += ["-i", str(f)]
        chains.append(f"[{k}:a]aresample=24000,apad=pad_dur={gap if k < len(files) - 1 else 0.3}[a{k}]")
    graph = ";".join(chains) + ";" + "".join(f"[a{k}]" for k in range(len(files))) + \
        f"concat=n={len(files)}:v=0:a=1,loudnorm=I=-16:TP=-1.5:LRA=11[out]"
    subprocess.run([_ffmpeg(), "-v", "error", "-y", *inputs, "-filter_complex", graph, "-map", "[out]",
                    "-ar", "44100", "-c:a", "libmp3lame", "-b:a", "192k", str(out_mp3)], check=True,
                   creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    return out_mp3


if __name__ == "__main__":
    # python studio/voice.py <script.docx> <out.mp3> <voice label|id> [rate] [pitch]
    v = sys.argv[3]
    v = VOICES[v][0] if v in VOICES else v
    make_voiceover(Path(sys.argv[1]), Path(sys.argv[2]), v, int(sys.argv[4]) if len(sys.argv) > 4 else 0,
                   int(sys.argv[5]) if len(sys.argv) > 5 else 0,
                   progress=lambda i, n: print(f"voice part {i}/{n}", flush=True))
    print("voice done", flush=True)
