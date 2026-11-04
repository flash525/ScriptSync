"""Generate the sample project: a 5-part script.docx, 5 numbered images and a ~30 s voice-over.

The voice-over is synthesized offline with the OS text-to-speech engine
(Windows SAPI, macOS `say`, or `espeak` on Linux).

    python samples/make_samples.py
"""

from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path

import docx
from PIL import Image, ImageDraw, ImageFont

HERE = Path(__file__).resolve().parent

PARTS = [
    "Water is always on the move. Every drop on Earth takes part in a long journey called the water cycle.",
    "First, the sun warms the oceans and lakes. Water turns into vapour and rises high into the sky.",
    "As the vapour cools, it forms tiny droplets. Millions of droplets gather together to make clouds.",
    "When the clouds grow heavy, the water falls back to the ground as rain, snow or hail.",
    "Rivers carry the water back to the sea, and the whole cycle begins again.",
]
COLORS = [(31, 119, 180), (255, 127, 14), (44, 160, 44), (214, 39, 40), (148, 103, 189)]


def make_script(path: Path) -> None:
    document = docx.Document()
    document.add_paragraph("The Water Cycle (sample script)")
    for i, text in enumerate(PARTS, start=1):
        document.add_paragraph(f"Part {i}:")
        document.add_paragraph(text)
    document.save(str(path))


def make_images(folder: Path) -> None:
    folder.mkdir(exist_ok=True)
    try:
        font = ImageFont.truetype("arial.ttf", 260)
    except OSError:
        font = ImageFont.load_default()
    sizes = [(1600, 900), (1200, 1200), (900, 1600), (1920, 1080), (1000, 700)]  # mixed aspect ratios
    for i, (color, size) in enumerate(zip(COLORS, sizes), start=1):
        img = Image.new("RGB", size, color)
        draw = ImageDraw.Draw(img)
        draw.text((size[0] // 2, size[1] // 2), str(i), fill="white", font=font, anchor="mm")
        ext = "png" if i % 2 else "jpg"
        img.save(folder / f"{i}.{ext}")


def make_audio(path: Path) -> None:
    text = " ".join(PARTS)
    if sys.platform == "win32":
        txt = path.with_suffix(".txt")
        txt.write_text(text, encoding="utf-8")
        ps = (
            "Add-Type -AssemblyName System.Speech;"
            "$s = New-Object System.Speech.Synthesis.SpeechSynthesizer;"
            "$s.Rate = 0;"
            f"$s.SetOutputToWaveFile('{path}');"
            f"$s.Speak([IO.File]::ReadAllText('{txt}'));"
            "$s.Dispose()"
        )
        subprocess.run(["powershell", "-NoProfile", "-Command", ps], check=True)
        txt.unlink()
    elif shutil.which("say"):
        aiff = path.with_suffix(".aiff")
        subprocess.run(["say", "-o", str(aiff), text], check=True)
        from scriptsync.media import find_ffmpeg

        subprocess.run([find_ffmpeg(), "-y", "-i", str(aiff), str(path)], check=True, capture_output=True)
        aiff.unlink()
    elif shutil.which("espeak"):
        subprocess.run(["espeak", "-w", str(path), text], check=True)
    else:
        raise SystemExit("No offline TTS engine found (SAPI / say / espeak). Record samples/voice.wav yourself.")


def main() -> None:
    make_script(HERE / "script.docx")
    make_images(HERE / "images")
    make_audio(HERE / "voice.wav")
    print("Sample files written to", HERE)


if __name__ == "__main__":
    main()
