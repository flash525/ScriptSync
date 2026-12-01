"""Make a voice-over from the script with free Microsoft Edge neural voices.

Each script part is spoken separately and joined with a short natural pause, so the
pictures later line up cleanly with the parts.

Resumable: finished parts are kept in <out>/_tts and never spoken twice. With no internet it
waits and continues by itself. A part that keeps failing does not stop the others; it is listed
in _tts/state.json and the Studio app asks the user (try again / change the text / skip).
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import os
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
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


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


def online(timeout: float = 5) -> bool:
    """Is the internet (Microsoft voice service) reachable right now?"""
    import socket
    for host in ("speech.platform.bing.com", "www.microsoft.com"):
        try:
            socket.create_connection((host, 443), timeout=timeout).close()
            return True
        except OSError:
            continue
    return False


def read_json(path: Path, default):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return default


def write_json(path: Path, data) -> None:
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, indent=1, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, path)


def _key(text: str, voice: str, rate: int, pitch: int) -> str:
    return hashlib.sha1(f"{voice}|{rate}|{pitch}|{text}".encode("utf-8")).hexdigest()[:16]


def make_voiceover(script: Path, out_mp3: Path, voice: str, rate: int = 0, pitch: int = 0, gap: float = 0.55,
                   progress: Optional[Callable[[int, int], None]] = None,
                   log: Callable[[str], None] = print) -> Path:
    parts = [t for t in script_parts(script) if t.strip()]
    if not parts:
        raise RuntimeError("the script has no text to read")
    n = len(parts)
    script, out_mp3 = Path(script).resolve(), Path(out_mp3).resolve()
    work = out_mp3.parent / "_tts"
    work.mkdir(parents=True, exist_ok=True)
    manifest_path, state_path, answers_path = work / "parts.json", work / "state.json", work / "answers.json"
    manifest = read_json(manifest_path, {})
    old = read_json(state_path, {})
    texts = {i: t for i, t in enumerate(parts, 1)}
    texts.update({int(k): v for k, v in old.get("edited", {}).items() if int(k) in texts})
    skipped: set[int] = {i for i in old.get("skipped", []) if i in texts}
    handled: set[str] = set(old.get("handled", []))
    issues: dict[int, dict] = {}

    def part_file(i: int) -> Path:
        return work / f"part_{i:03d}.mp3"

    def ok(i: int) -> bool:
        if i in skipped:
            return True
        f = part_file(i)
        if not (f.exists() and f.stat().st_size > 1000):
            return False
        k = manifest.get(str(i))   # parts from older runs have no entry: keep them
        return k is None or k == _key(texts[i], voice, rate, pitch)

    def state(name: str, **extra) -> None:
        write_json(state_path, {
            "state": name, "done": sum(1 for i in texts if ok(i)), "total": n, "at": time.time(),
            "issues": [issues[i] for i in sorted(issues)], "handled": sorted(handled), "skipped": sorted(skipped),
            "edited": {str(i): t for i, t in texts.items() if t != parts[i - 1]}, **extra})

    def speak(i: int) -> Optional[str]:
        """Speak part i. Waits for the internet as long as needed. Returns an error text, or None if it worked."""
        last = ""
        for _attempt in range(3):
            try:
                say(texts[i], voice, rate, pitch, part_file(i), tries=2)
                manifest[str(i)] = _key(texts[i], voice, rate, pitch)
                write_json(manifest_path, manifest)
                return None
            except Exception as exc:  # noqa: BLE001
                last = f"{type(exc).__name__}: {exc}"[:300]
            if not online():
                log(f"no internet — waiting (part {i}/{n}), will continue by itself")
                waited = 0
                while not online():
                    state("waiting_internet", part=i, waited=waited)
                    time.sleep(10)
                    waited += 10
                log("internet is back — continuing")
                state("running", part=i)
        return last or "the voice service returned no audio"

    def check_answers() -> None:
        for a in read_json(answers_path, []):
            aid, i = str(a.get("id")), int(a.get("index", 0))
            if aid in handled or i not in texts:
                continue
            handled.add(aid)
            if a.get("action") == "skip":
                skipped.add(i)
                issues.pop(i, None)
                log(f"part {i}: skipped (a short silence instead)")
                continue
            if (a.get("text") or "").strip():
                texts[i] = a["text"].strip()
            skipped.discard(i)
            log(f"part {i}: trying again" + (" with your new text" if a.get("text") else ""))
            err = speak(i)
            if err:
                issues[i] = {"index": i, "text": texts[i], "error": err, "at": time.time()}
                log(f"part {i} failed again: {err}")
            else:
                issues.pop(i, None)
                log(f"part {i}: done")

    # 1) every part; finished ones from an earlier run are reused
    for i in texts:
        if not ok(i):
            state("running", part=i)
            err = speak(i)
            if err:
                log(f"part {i} failed: {err} — continuing with the next parts, the app will ask you about it")
                issues[i] = {"index": i, "text": texts[i], "error": err, "at": time.time()}
        if progress:
            progress(i, n)
        if i % 5 == 0 or issues:
            check_answers()

    # 2) failed parts: wait for the user's answer in the app, and retry by itself every 2 minutes
    last_retry = time.time()
    while issues:
        state("needs_you")
        time.sleep(3)
        check_answers()
        if issues and time.time() - last_retry > 120 and online():
            last_retry = time.time()
            for i in list(issues):
                if not speak(i):
                    issues.pop(i)
                    log(f"part {i}: worked on a retry")

    # 3) join: each part -> the same wav format with its pause, then one short list file
    #    (passing hundreds of files on one command line is too long for Windows)
    state("joining")
    log("joining the parts")
    joined = []
    for k, i in enumerate(texts):
        pad = gap if k < n - 1 else 0.3
        w = work / f"n_{i:03d}.wav"
        if i in skipped:
            cmd = [_ffmpeg(), "-v", "error", "-y", "-f", "lavfi", "-i", "anullsrc=r=24000:cl=mono",
                   "-t", f"{1.0 + pad:.2f}", "-c:a", "pcm_s16le", str(w)]
        else:
            cmd = [_ffmpeg(), "-v", "error", "-y", "-i", str(part_file(i)), "-af", f"apad=pad_dur={pad}",
                   "-ac", "1", "-ar", "24000", "-c:a", "pcm_s16le", str(w)]
        subprocess.run(cmd, check=True, creationflags=NO_WINDOW)
        joined.append(w)
    lst = work / "list.txt"
    lst.write_text("".join(f"file '{w.name}'\n" for w in joined), encoding="utf-8")
    subprocess.run([_ffmpeg(), "-v", "error", "-y", "-f", "concat", "-safe", "0", "-i", lst.name,
                    "-af", "loudnorm=I=-16:TP=-1.5:LRA=11", "-ar", "44100", "-c:a", "libmp3lame", "-b:a", "192k",
                    str(out_mp3)], check=True, creationflags=NO_WINDOW, cwd=str(work))
    for w in joined:
        w.unlink(missing_ok=True)
    state("done")
    return out_mp3


if __name__ == "__main__":
    # python studio/voice.py <script.docx> <out.mp3> <voice label|id> [rate] [pitch]
    v = sys.argv[3]
    v = VOICES[v][0] if v in VOICES else v
    make_voiceover(Path(sys.argv[1]), Path(sys.argv[2]), v, int(sys.argv[4]) if len(sys.argv) > 4 else 0,
                   int(sys.argv[5]) if len(sys.argv) > 5 else 0,
                   progress=lambda i, n: print(f"voice part {i}/{n}", flush=True),
                   log=lambda m: print(m, flush=True))
    print("voice done", flush=True)
