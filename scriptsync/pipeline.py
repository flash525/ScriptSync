"""High-level pipeline shared by the CLI and the review UI."""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from typing import Callable, Optional

from .aligner import AlignOptions, align_parts, refine_with_whisperx
from .config import Config
from .exporters.capcut import CapCutExportError, export_capcut, version_banner
from .exporters.ffmpeg_render import render_mp4
from .exporters.srt import export_srt
from .images import map_images_to_parts, scan_images
from .media import audio_duration, check_audio_file
from .models import Timeline
from .script_parser import parse_script
from .timeline import build_timeline
from .transcriber import pick_device, transcribe

log = logging.getLogger(__name__)

Progress = Callable[[str, float], None]  # (stage, fraction)


class Target(str, Enum):
    """Export targets."""

    capcut = "capcut"
    mp4 = "mp4"
    srt = "srt"
    none = "none"


@dataclass
class ExportResult:
    """What an export produced."""

    outputs: dict[str, Path] = field(default_factory=dict)
    fell_back: bool = False
    error: Optional[str] = None


def align_project(audio: str | Path, script: str | Path, images_dir: str | Path, out_dir: str | Path,
                  config: Config, progress: Optional[Progress] = None) -> Timeline:
    """Parse, transcribe, align and map images; save timeline.json and parts.srt in out_dir.

    Returns:
        The built Timeline.
    """
    audio = check_audio_file(audio)
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    parts = parse_script(script, config.parts_mode, config.separator, config.heading_regex)
    images, unnumbered = scan_images(images_dir, config.ocr_fallback)
    report = map_images_to_parts(images, [p.index for p in parts], unnumbered)
    for line in report.summary_lines():
        log.warning(line)

    duration = audio_duration(audio)
    words = transcribe(
        audio, model=config.model, language=config.language, device=config.device,
        compute_type=config.compute_type, beam_size=config.beam_size, vad_filter=config.vad_filter,
        use_cache=config.use_cache, progress=(lambda f: progress("transcribe", f)) if progress else None,
    )
    if progress:
        progress("align", 0.0)
    matches = align_parts(parts, words, duration, AlignOptions(
        anchor_words=config.anchor_words, first_part_at_zero=config.first_part_at_zero,
        min_segment_seconds=config.min_segment_seconds,
    ))
    if config.use_whisperx:
        matches = refine_with_whisperx(audio, parts, matches, words, config.language, pick_device(config.device)[0])
    timeline = build_timeline(parts, matches, report, audio, duration, config, script, images_dir)
    timeline.save(out_dir / "timeline.json")
    export_srt(timeline, out_dir / "parts.srt")
    if progress:
        progress("align", 1.0)
    return timeline


def export_timeline(timeline: Timeline, target: Target, out_dir: str | Path, config: Config,
                    drafts_dir: Optional[Path] = None, register: bool = False,
                    progress: Optional[Progress] = None) -> ExportResult:
    """Export a timeline. A failed CapCut export falls back to an MP4 render automatically."""
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    result = ExportResult()
    stem = Path(timeline.audio_path).stem

    if target is Target.srt:
        result.outputs["srt"] = export_srt(timeline, out_dir / f"{stem}.srt",
                                           config.subtitle_max_chars if config.subtitles else None)
        return result

    if target is Target.capcut:
        try:
            if drafts_dir is None:
                raise CapCutExportError("No CapCut drafts folder found. Pass --capcut-drafts-dir.")
            result.outputs["capcut"] = export_capcut(timeline, drafts_dir, config, register=register)
            return result
        except CapCutExportError as exc:
            result.error = str(exc)
            result.fell_back = True
            log.error("CapCut export failed: %s", exc)
            log.error("Versions: %s", version_banner())
            log.warning("Falling back to MP4 render with FFmpeg")

    if target in (Target.mp4, Target.capcut):
        result.outputs["mp4"] = render_mp4(timeline, out_dir / f"{stem}.mp4", config,
                                           progress=(lambda f: progress("render", f)) if progress else None)
        result.outputs["srt"] = export_srt(timeline, out_dir / f"{stem}.srt")
    return result
