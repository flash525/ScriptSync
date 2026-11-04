"""Transcribe the voice-over with word timestamps (faster-whisper), cached as JSON."""

from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Callable, Optional

from tqdm import tqdm

from .media import audio_duration, check_audio_file
from .models import Word

log = logging.getLogger(__name__)

CACHE_VERSION = 1
ProgressCallback = Callable[[float], None]  # receives a fraction 0..1


def pick_device(device: str = "auto", compute_type: str = "auto") -> tuple[str, str]:
    """Choose (device, compute_type): CUDA float16 when a GPU is available, else CPU int8."""
    if device == "auto":
        try:
            import ctranslate2

            device = "cuda" if ctranslate2.get_cuda_device_count() > 0 else "cpu"
        except Exception:
            device = "cpu"
    if compute_type == "auto":
        compute_type = "float16" if device == "cuda" else "int8"
    return device, compute_type


def model_for_language(model: str, language: Optional[str]) -> str:
    """English-only models ('small.en') cannot transcribe other languages; use the multilingual one instead."""
    if model.endswith(".en") and language not in ("en",):
        multilingual = model[:-3]
        log.warning("Model '%s' is English-only; using '%s' for language '%s'", model, multilingual, language or "auto")
        return multilingual
    return model


def cache_path(audio: Path, model: str, language: Optional[str]) -> Path:
    """Cache file next to the audio: <name>.<model>.<lang>.words.json."""
    safe_model = model.replace("/", "_").replace("\\", "_")
    return audio.with_name(f"{audio.name}.{safe_model}.{language or 'auto'}.words.json")


def _fingerprint(audio: Path) -> dict:
    stat = audio.stat()
    return {"size": stat.st_size, "mtime_ns": stat.st_mtime_ns}


def load_cached(audio: Path, model: str, language: Optional[str]) -> Optional[list[Word]]:
    """Return cached words when the cache matches the current audio file."""
    path = cache_path(audio, model, language)
    if not path.is_file():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    if data.get("version") != CACHE_VERSION or data.get("audio") != _fingerprint(audio):
        log.info("Transcript cache is stale, re-transcribing")
        return None
    return [Word(**w) for w in data["words"]]


def save_cache(audio: Path, model: str, language: Optional[str], words: list[Word], detected: str) -> Path:
    """Write words to the cache file next to the audio."""
    path = cache_path(audio, model, language)
    payload = {
        "version": CACHE_VERSION,
        "audio": _fingerprint(audio),
        "model": model,
        "language": detected,
        "words": [w.model_dump() for w in words],
    }
    try:
        path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    except OSError as exc:  # read-only folder: caching is best-effort
        log.warning("Could not write transcript cache %s: %s", path, exc)
    return path


def transcribe(
    audio_path: str | Path,
    model: str = "medium",
    language: Optional[str] = "en",
    device: str = "auto",
    compute_type: str = "auto",
    beam_size: int = 5,
    vad_filter: bool = True,
    use_cache: bool = True,
    progress: Optional[ProgressCallback] = None,
) -> list[Word]:
    """Transcribe audio into words with start/end timestamps.

    Args:
        audio_path: mp3/wav/m4a file.
        model: faster-whisper model name (tiny, base, small, medium, large-v3, ...).
        language: ISO code (en, ur, hi, ar) or None to auto-detect.
        device: auto, cpu or cuda.
        compute_type: auto, int8, float16, ...
        beam_size: Decoding beam size (lower is faster).
        vad_filter: Skip silence with Silero VAD.
        use_cache: Reuse/write the JSON transcript cache next to the audio.
        progress: Optional callback receiving progress 0..1 (used by the UI).

    Returns:
        Words in time order.
    """
    audio = check_audio_file(audio_path)
    model = model_for_language(model, language)
    if use_cache:
        cached = load_cached(audio, model, language)
        if cached is not None:
            log.info("Using cached transcript (%d words) from %s", len(cached), cache_path(audio, model, language).name)
            if progress:
                progress(1.0)
            return cached

    from faster_whisper import WhisperModel

    device, compute_type = pick_device(device, compute_type)
    log.info("Loading Whisper model '%s' on %s (%s). First use downloads the model.", model, device, compute_type)
    try:
        whisper = WhisperModel(model, device=device, compute_type=compute_type)
    except Exception as exc:
        if device == "cuda":
            log.warning("CUDA failed (%s); falling back to CPU int8", exc)
            whisper = WhisperModel(model, device="cpu", compute_type="int8")
        else:
            raise

    total = audio_duration(audio)
    segments, info = whisper.transcribe(
        str(audio),
        language=language,
        word_timestamps=True,
        vad_filter=vad_filter,
        beam_size=beam_size,
        condition_on_previous_text=False,  # reduces hallucinated repetition on long files
    )
    if language is None:
        log.info("Detected language: %s (p=%.2f)", info.language, info.language_probability)

    words: list[Word] = []
    total_s = max(1, int(total + 0.999))
    with tqdm(total=total_s, unit="s", desc="Transcribing") as bar:
        for segment in segments:
            for w in segment.words or []:
                text = w.word.strip()
                if text:
                    words.append(Word(text=text, start=round(w.start, 3), end=round(w.end, 3), probability=round(w.probability, 3)))
            bar.update(min(total_s, int(segment.end)) - bar.n)
            if progress and total:
                progress(min(1.0, segment.end / total))
        bar.update(total_s - bar.n)

    if not words:
        log.warning("Whisper returned no words. Is the audio silent or in a different language?")
    if use_cache:
        save_cache(audio, model, language, words, info.language)
    log.info("Transcribed %d words", len(words))
    return words
