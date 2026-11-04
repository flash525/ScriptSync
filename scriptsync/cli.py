"""Command-line interface: scriptsync run | align | export | ui | doctor."""

from __future__ import annotations

import logging
import os
import subprocess
import sys
from pathlib import Path
from typing import Optional

import typer
from rich.console import Console
from rich.logging import RichHandler
from rich.table import Table

from . import __version__
from .config import Config, MissingImagePolicy, PartsMode, load_config, load_user_state, save_user_state
from .exporters.capcut import capcut_version, detect_drafts_dir, library_version
from .media import MediaError, ffmpeg_version, find_ffmpeg
from .models import FitMode, Timeline
from .pipeline import ExportResult, Target, align_project, export_timeline
from .script_parser import ScriptError
from .timeline import TimelineError, format_time, load_timeline, summarize

app = typer.Typer(add_completion=False, no_args_is_help=True, help="Place numbered images on a voice-over timeline and export to CapCut or MP4.")
console = Console()
log = logging.getLogger("scriptsync")

# ---- shared options -------------------------------------------------------------------------
ConfigOpt = typer.Option(None, "--config", "-c", help="Path to config.yaml (default: ./config.yaml if present).")
PartsModeOpt = typer.Option(None, "--parts-mode", help="How parts are marked: heading, paragraph or separator.")
SeparatorOpt = typer.Option(None, "--separator", help="Separator line for --parts-mode separator (e.g. ---).")
LanguageOpt = typer.Option(None, "--language", "-l", help="Voice-over language: en, ur, hi, ar ... or auto.")
ModelOpt = typer.Option(None, "--model", "-m", help="Whisper model: tiny, base, small, medium, large-v3 ...")
DeviceOpt = typer.Option(None, "--device", help="auto, cpu or cuda.")
ThresholdOpt = typer.Option(None, "--confidence-threshold", help="Flag parts below this confidence (0-1).")
FitOpt = typer.Option(None, "--fit-mode", help="fit, fill or blur-background.")
TransitionsOpt = typer.Option(None, "--transitions/--no-transitions", help="Cross-dissolve between images (CapCut).")
ZoomOpt = typer.Option(None, "--zoom/--no-zoom", help="Slow Ken Burns zoom on each image (CapCut).")
SubtitlesOpt = typer.Option(None, "--subtitles/--no-subtitles", help="Add a subtitle track from the script (CapCut).")
DraftsOpt = typer.Option(None, "--capcut-drafts-dir", help="CapCut drafts folder (auto-detected by default).")
MissingOpt = typer.Option(None, "--missing-image", help="When a part has no image: previous, black or error.")
FirstWordOpt = typer.Option(None, "--start-at-first-word/--start-at-zero", help="Start part 1 at the first spoken word instead of 0:00.")
WhisperXOpt = typer.Option(None, "--whisperx/--no-whisperx", help="Refine boundaries with WhisperX forced alignment (if installed).")
ResOpt = typer.Option(None, "--resolution", help="Output size WIDTHxHEIGHT, e.g. 1920x1080 or 1080x1920.")
FpsOpt = typer.Option(None, "--fps", help="Frames per second.")
RegisterOpt = typer.Option(False, "--register", help="Also add the draft to CapCut's project list (close CapCut first; a backup is made).")
VerboseOpt = typer.Option(False, "--verbose", "-v", help="Debug logging.")


def _setup_logging(verbose: bool) -> None:
    logging.basicConfig(level=logging.DEBUG if verbose else logging.INFO, format="%(message)s", datefmt="[%X]",
                        handlers=[RichHandler(console=console, show_path=False, markup=False)], force=True)
    for noisy in ("httpx", "huggingface_hub", "faster_whisper", "urllib3", "filelock"):
        logging.getLogger(noisy).setLevel(logging.WARNING if not verbose else logging.INFO)
    os.environ.setdefault("HF_HUB_DISABLE_SYMLINKS_WARNING", "1")


def _build_config(config_path: Optional[Path], **flags) -> Config:
    resolution = flags.pop("resolution", None)
    first_word = flags.pop("start_at_first_word", None)
    if resolution:
        try:
            w, h = (int(x) for x in resolution.lower().split("x"))
        except ValueError:
            raise typer.BadParameter("Use WIDTHxHEIGHT, e.g. 1920x1080") from None
        flags.update(width=w, height=h)
    if first_word is not None:
        flags["first_part_at_zero"] = not first_word
    return load_config(config_path).merged(**flags)


def _fail(message: str, code: int = 1) -> None:
    console.print(f"[bold red]Error:[/] {message}")
    raise typer.Exit(code)


def resolve_drafts_dir(config: Config, interactive: Optional[bool] = None) -> Optional[Path]:
    """Pick the CapCut drafts folder: flag/config > confirmed folder from a previous run > auto-detect (asks once)."""
    if config.capcut_drafts_dir:
        return Path(config.capcut_drafts_dir).expanduser()
    state = load_user_state()
    saved = state.get("capcut_drafts_dir")
    if saved and Path(saved).is_dir():
        return Path(saved)
    detected = detect_drafts_dir()
    interactive = sys.stdin.isatty() if interactive is None else interactive
    if not interactive:
        if detected:
            log.info("Using detected CapCut drafts folder: %s", detected)
        return detected
    if detected and typer.confirm(f"Write CapCut drafts to\n  {detected}\n?", default=True):
        chosen = detected
    else:
        answer = typer.prompt("CapCut drafts folder (CapCut > Settings > Draft location)", default="", show_default=False)
        if not answer.strip():
            return None
        chosen = Path(answer.strip().strip('"')).expanduser()
        if not chosen.is_dir():
            _fail(f"Folder does not exist: {chosen}")
    state["capcut_drafts_dir"] = str(chosen)
    save_user_state(state)
    console.print(f"Saved drafts folder to {Path.home() / '.scriptsync' / 'state.yaml'}")
    return chosen


def print_summary(timeline: Timeline, threshold: float, result: Optional[ExportResult] = None) -> None:
    """Print the per-part table and the end-of-run summary."""
    table = Table(title="Timeline", show_lines=False)
    for col in ("Part", "Start", "End", "Conf.", "Image", "Text"):
        table.add_column(col, overflow="ellipsis", no_wrap=True, max_width=48 if col == "Text" else None)
    for seg in timeline.segments:
        style = "yellow" if seg.needs_review else None
        conf = f"{seg.confidence:.2f}" + (" !" if seg.needs_review else "")
        image = Path(seg.image_path).name if seg.image_path else "(black)"
        table.add_row(f"{seg.part_index}" + (f".{seg.sub_index + 1}" if seg.sub_index else ""), format_time(seg.start),
                      format_time(seg.end), conf, image, seg.text[:60], style=style)
    console.print(table)
    s = summarize(timeline)
    console.print(
        f"[bold]Summary:[/] {s['parts']} parts, {s['matched']} matched, "
        f"[{'yellow' if s['flagged'] else 'green'}]{s['flagged']} flagged for review (< {threshold:.2f})[/], "
        f"{s['black_frames']} black frames, total duration {format_time(s['duration'])}"
    )
    flagged = sorted({seg.part_index for seg in timeline.segments if seg.needs_review})
    if flagged:
        console.print(f"Review parts {flagged} in timeline.json or with [bold]scriptsync ui[/].")
    if result:
        for kind, path in result.outputs.items():
            console.print(f"[green]{kind.upper()}:[/] {path}")
        if result.fell_back:
            console.print("[yellow]CapCut export failed, so an MP4 was rendered instead.[/]")
        if "capcut" in result.outputs:
            console.print("Open CapCut (restart it if it was running) - the new draft appears in your projects.")


def _guard(fn):
    """Turn known errors into friendly messages."""
    try:
        return fn()
    except (ScriptError, MediaError, TimelineError, FileNotFoundError, ValueError) as exc:
        _fail(str(exc))
    except KeyboardInterrupt:
        _fail("Interrupted", 130)


@app.command()
def run(
    audio: Path = typer.Option(..., "--audio", "-a", help="Voice-over (mp3, wav, m4a)."),
    script: Path = typer.Option(..., "--script", "-s", help="Script .docx with parts."),
    images: Path = typer.Option(..., "--images", "-i", help="Folder with images named 1.jpg, 2.png, ..."),
    out: Path = typer.Option(Path("output"), "--out", "-o", help="Output folder."),
    export: Target = typer.Option(Target.capcut, "--export", "-e", help="capcut, mp4, srt or none."),
    config_path: Optional[Path] = ConfigOpt, parts_mode: Optional[PartsMode] = PartsModeOpt,
    separator: Optional[str] = SeparatorOpt, language: Optional[str] = LanguageOpt, model: Optional[str] = ModelOpt,
    device: Optional[str] = DeviceOpt, confidence_threshold: Optional[float] = ThresholdOpt,
    fit_mode: Optional[FitMode] = FitOpt, transitions: Optional[bool] = TransitionsOpt, zoom: Optional[bool] = ZoomOpt,
    subtitles: Optional[bool] = SubtitlesOpt, capcut_drafts_dir: Optional[Path] = DraftsOpt,
    missing_image: Optional[MissingImagePolicy] = MissingOpt, start_at_first_word: Optional[bool] = FirstWordOpt,
    whisperx: Optional[bool] = WhisperXOpt, resolution: Optional[str] = ResOpt, fps: Optional[int] = FpsOpt,
    register: bool = RegisterOpt, verbose: bool = VerboseOpt,
) -> None:
    """Transcribe, align, build timeline.json and export (CapCut by default, MP4 fallback)."""
    _setup_logging(verbose)
    config = _build_config(config_path, parts_mode=parts_mode, separator=separator, language=language, model=model,
                           device=device, confidence_threshold=confidence_threshold, fit_mode=fit_mode,
                           transitions=transitions, zoom=zoom, subtitles=subtitles,
                           capcut_drafts_dir=str(capcut_drafts_dir) if capcut_drafts_dir else None,
                           missing_image=missing_image, start_at_first_word=start_at_first_word,
                           use_whisperx=whisperx, resolution=resolution, fps=fps)
    if export in (Target.capcut, Target.mp4):
        _guard(find_ffmpeg)
    timeline = _guard(lambda: align_project(audio, script, images, out, config))
    console.print(f"Timeline saved to {out / 'timeline.json'}")
    result = None
    if export is not Target.none:
        drafts = resolve_drafts_dir(config) if export is Target.capcut else None
        result = _guard(lambda: export_timeline(timeline, export, out, config, drafts, register))
    print_summary(timeline, config.confidence_threshold, result)


@app.command()
def align(
    audio: Path = typer.Option(..., "--audio", "-a"), script: Path = typer.Option(..., "--script", "-s"),
    images: Path = typer.Option(..., "--images", "-i"), out: Path = typer.Option(Path("output"), "--out", "-o"),
    config_path: Optional[Path] = ConfigOpt, parts_mode: Optional[PartsMode] = PartsModeOpt,
    separator: Optional[str] = SeparatorOpt, language: Optional[str] = LanguageOpt, model: Optional[str] = ModelOpt,
    device: Optional[str] = DeviceOpt, confidence_threshold: Optional[float] = ThresholdOpt,
    fit_mode: Optional[FitMode] = FitOpt, missing_image: Optional[MissingImagePolicy] = MissingOpt,
    start_at_first_word: Optional[bool] = FirstWordOpt, whisperx: Optional[bool] = WhisperXOpt,
    resolution: Optional[str] = ResOpt, fps: Optional[int] = FpsOpt, verbose: bool = VerboseOpt,
) -> None:
    """Only produce timeline.json (and parts.srt) for review / hand editing."""
    _setup_logging(verbose)
    config = _build_config(config_path, parts_mode=parts_mode, separator=separator, language=language, model=model,
                           device=device, confidence_threshold=confidence_threshold, fit_mode=fit_mode,
                           missing_image=missing_image, start_at_first_word=start_at_first_word,
                           use_whisperx=whisperx, resolution=resolution, fps=fps)
    timeline = _guard(lambda: align_project(audio, script, images, out, config))
    print_summary(timeline, config.confidence_threshold)
    console.print(f"Timeline saved to {out / 'timeline.json'}. Edit it, then: scriptsync export {out / 'timeline.json'} --target capcut")


@app.command()
def export(
    timeline_path: Path = typer.Argument(..., help="timeline.json produced by align/run."),
    target: Target = typer.Option(Target.capcut, "--target", "-t", help="capcut, mp4 or srt."),
    out: Optional[Path] = typer.Option(None, "--out", "-o", help="Output folder (default: next to timeline.json)."),
    config_path: Optional[Path] = ConfigOpt, fit_mode: Optional[FitMode] = FitOpt,
    transitions: Optional[bool] = TransitionsOpt, zoom: Optional[bool] = ZoomOpt, subtitles: Optional[bool] = SubtitlesOpt,
    capcut_drafts_dir: Optional[Path] = DraftsOpt, resolution: Optional[str] = ResOpt, fps: Optional[int] = FpsOpt,
    register: bool = RegisterOpt, verbose: bool = VerboseOpt,
) -> None:
    """Export an existing (possibly hand-edited) timeline.json without re-transcribing."""
    _setup_logging(verbose)
    config = _build_config(config_path, fit_mode=fit_mode, transitions=transitions, zoom=zoom, subtitles=subtitles,
                           capcut_drafts_dir=str(capcut_drafts_dir) if capcut_drafts_dir else None,
                           resolution=resolution, fps=fps)
    timeline = _guard(lambda: load_timeline(timeline_path))
    # settings given on the command line override the ones stored in the timeline
    if fit_mode or resolution or fps:
        timeline.settings = timeline.settings.model_copy(update={
            k: v for k, v in dict(fit_mode=fit_mode, fps=fps,
                                  width=config.width if resolution else None,
                                  height=config.height if resolution else None).items() if v is not None})
    if target in (Target.capcut, Target.mp4):
        _guard(find_ffmpeg)
    drafts = resolve_drafts_dir(config) if target is Target.capcut else None
    result = _guard(lambda: export_timeline(timeline, target, out or timeline_path.parent, config, drafts, register))
    print_summary(timeline, config.confidence_threshold, result)


@app.command()
def ui(port: int = typer.Option(8501, help="Port for the review screen.")) -> None:
    """Launch the Streamlit review screen."""
    try:
        import streamlit  # noqa: F401
    except ImportError:
        _fail("Streamlit is not installed: pip install \"scriptsync[ui]\" (or pip install streamlit)")
    page = Path(__file__).with_name("review_ui.py")
    raise typer.Exit(subprocess.call([sys.executable, "-m", "streamlit", "run", str(page), "--server.port", str(port),
                                      "--server.maxUploadSize", "2000", "--server.enableStaticServing", "true",
                                      "--client.toolbarMode", "minimal", "--browser.gatherUsageStats", "false"]))


@app.command()
def doctor() -> None:
    """Check FFmpeg, Whisper device, CapCut folder and library versions."""
    from .transcriber import pick_device

    table = Table(show_header=False)
    table.add_row("ScriptSync", __version__)
    table.add_row("Python", sys.version.split()[0])
    try:
        table.add_row("FFmpeg", f"{ffmpeg_version()}  ({find_ffmpeg()})")
    except MediaError as exc:
        table.add_row("FFmpeg", f"[red]{exc}[/]")
    device, compute = pick_device()
    table.add_row("Whisper device", f"{device} ({compute})")
    table.add_row("pyJianYingDraft", library_version())
    table.add_row("CapCut", capcut_version())
    detected = detect_drafts_dir()
    table.add_row("Detected drafts folder", str(detected) if detected else "[yellow]not found[/]")
    table.add_row("Confirmed drafts folder", str(load_user_state().get("capcut_drafts_dir", "(not yet confirmed)")))
    console.print(table)


@app.callback(invoke_without_command=True)
def main(version: bool = typer.Option(False, "--version", help="Show version and exit.")) -> None:
    """ScriptSync command-line tool."""
    if version:
        console.print(__version__)
        raise typer.Exit()


if __name__ == "__main__":
    app()
