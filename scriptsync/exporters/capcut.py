"""Export the timeline as a new CapCut draft using pyJianYingDraft.

The draft contains one audio track (the full voice-over) and one video track with every image at
its exact start and duration (microseconds). Existing drafts are never modified: a new folder with
a unique name is always created, and a partially written draft is removed if anything fails.
"""

from __future__ import annotations

import json
import logging
import os
import platform
import re
import shutil
import sys
import time
import uuid
from importlib import metadata
from pathlib import Path
from typing import Optional

from ..config import Config
from ..images import black_image, ensure_editor_compatible
from ..models import FitMode, Timeline
from ..timeline import seconds_to_us, segment_bounds_us
from .srt import export_srt

log = logging.getLogger(__name__)


class CapCutExportError(Exception):
    """Raised when the CapCut draft cannot be written."""


def library_version() -> str:
    """Installed pyJianYingDraft version."""
    try:
        return metadata.version("pyJianYingDraft")
    except metadata.PackageNotFoundError:
        return "not installed"


def candidate_drafts_dirs() -> list[Path]:
    """Common CapCut / JianYing draft folders for this OS."""
    home = Path.home()
    if sys.platform == "win32":
        local = Path(os.environ.get("LOCALAPPDATA", home / "AppData" / "Local"))
        return [
            local / "CapCut" / "User Data" / "Projects" / "com.lveditor.draft",
            local / "JianyingPro" / "User Data" / "Projects" / "com.lveditor.draft",
        ]
    if sys.platform == "darwin":
        return [
            home / "Movies" / "CapCut" / "User Data" / "Projects" / "com.lveditor.draft",
            home / "Library" / "Containers" / "com.lemon.lvoverseas" / "Data" / "Movies" / "CapCut" / "User Data"
            / "Projects" / "com.lveditor.draft",
            home / "Movies" / "JianyingPro" / "User Data" / "Projects" / "com.lveditor.draft",
        ]
    return []


def detect_drafts_dir() -> Optional[Path]:
    """Return the first existing default drafts folder, if any."""
    return next((p for p in candidate_drafts_dirs() if p.is_dir()), None)


def capcut_version() -> str:
    """Best-effort installed CapCut version (Windows: highest folder in %LOCALAPPDATA%/CapCut/Apps)."""
    if sys.platform == "win32":
        apps = Path(os.environ.get("LOCALAPPDATA", "")) / "CapCut" / "Apps"
        versions = [p.name for p in apps.glob("*") if p.is_dir() and re.fullmatch(r"\d+(\.\d+)+", p.name)]
        if versions:
            return max(versions, key=lambda v: tuple(int(x) for x in v.split(".")))
    if sys.platform == "darwin":
        plist = Path("/Applications/CapCut.app/Contents/Info.plist")
        if plist.is_file():
            import plistlib

            try:
                return plistlib.loads(plist.read_bytes()).get("CFBundleShortVersionString", "unknown")
            except Exception:
                pass
    return "unknown"


def version_banner() -> str:
    """One line naming the library and CapCut versions (for error messages)."""
    return f"pyJianYingDraft {library_version()}, CapCut {capcut_version()}, {platform.system()} {platform.release()}"


def unique_draft_name(drafts_dir: Path, base: str) -> str:
    """Return a draft folder name that does not exist yet."""
    base = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", base).strip(" .") or "ScriptSync"
    name = f"{base}_{time.strftime('%Y%m%d_%H%M%S')}"
    candidate, n = name, 2
    while (drafts_dir / candidate).exists():
        candidate, n = f"{name}_{n}", n + 1
    return candidate


def _copy_media(src: Path, media_dir: Path, used: dict[Path, Path]) -> Path:
    """Copy a media file into the draft folder once; return the copy's path."""
    src = src.resolve()
    if src in used:
        return used[src]
    target = media_dir / src.name
    n = 2
    while target.exists():
        target = media_dir / f"{src.stem}_{n}{src.suffix}"
        n += 1
    shutil.copy2(src, target)
    used[src] = target
    return target


def _fill_scale(img_w: int, img_h: int, width: int, height: int) -> float:
    """Scale factor (relative to CapCut's default 'fit') that makes the image cover the canvas."""
    fit = min(width / img_w, height / img_h)
    cover = max(width / img_w, height / img_h)
    return cover / fit


_TEMPLATE_APP_IDS = {3704}  # pyJianYingDraft's template says it was made by JianYing 5.9 (app_id 3704)


def _reference_platform(drafts_dir: Path, exclude: Path) -> Optional[dict]:
    """Return the `platform` block of the newest draft that the installed editor created itself.

    CapCut refuses drafts whose platform says they come from another app (JianYing), showing
    "Current project is from an unusual path". Copying the platform of a real draft on this PC fixes that.
    """
    drafts = sorted((p for p in drafts_dir.iterdir() if p.is_dir() and p != exclude),
                    key=lambda p: p.stat().st_mtime, reverse=True)
    for folder in drafts[:30]:
        content = folder / "draft_content.json"
        try:
            data = json.loads(content.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue  # missing or encrypted
        platform_ = data.get("last_modified_platform") or data.get("platform")
        if isinstance(platform_, dict) and platform_.get("app_id") not in _TEMPLATE_APP_IDS and platform_.get("app_source"):
            return platform_
    return None


def _fallback_platform(drafts_dir: Path) -> dict:
    """Platform block for CapCut when no real draft exists to copy from."""
    is_capcut = "capcut" in str(drafts_dir).lower()
    version = capcut_version()
    return {
        "os": "windows" if sys.platform == "win32" else "mac",
        "os_version": platform.version(),
        "app_id": 359289 if is_capcut else 3704,
        "app_version": ".".join(version.split(".")[:3]) if version != "unknown" else "9.0.0",
        "app_source": "cc" if is_capcut else "lv",
        "device_id": "", "hard_disk_id": "", "mac_address": "",
    }


def _patch_content(draft_dir: Path, drafts_dir: Path) -> None:
    """Make draft_content.json look like it was made by the installed CapCut on this PC."""
    path = draft_dir / "draft_content.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    ref = _reference_platform(drafts_dir, draft_dir) or _fallback_platform(drafts_dir)
    data["platform"] = dict(ref)
    data["last_modified_platform"] = dict(ref)
    for kind in ("videos", "audios"):
        for material in data.get("materials", {}).get(kind, []):
            if isinstance(material.get("path"), str):
                material["path"] = material["path"].replace("\\", "/")
    path.write_text(json.dumps(data, ensure_ascii=False, indent=4), encoding="utf-8")
    log.debug("Draft platform set to %s %s (app_id %s)", ref.get("app_source"), ref.get("app_version"), ref.get("app_id"))


def _write_meta(draft_dir: Path, name: str, duration_us: int) -> None:
    """Fill in draft_meta_info.json so CapCut shows the right name, path and duration."""
    meta_path = draft_dir / "draft_meta_info.json"
    meta = json.loads(meta_path.read_text(encoding="utf-8")) if meta_path.is_file() else {}
    now_us = int(time.time() * 1_000_000)
    meta.update({
        "draft_name": name,
        "draft_fold_path": draft_dir.as_posix(),
        "draft_root_path": draft_dir.parent.as_posix(),
        "draft_id": str(uuid.uuid4()).upper(),
        "tm_draft_create": now_us,
        "tm_draft_modified": now_us,
        "tm_duration": duration_us,
    })
    meta_path.write_text(json.dumps(meta, ensure_ascii=False, indent=1), encoding="utf-8")


def register_in_root_meta(draft_dir: Path) -> bool:
    """Add the draft to CapCut's root_meta_info.json (backed up first). Close CapCut before using this.

    Returns True when the entry was added.
    """
    root = draft_dir.parent / "root_meta_info.json"
    if not root.is_file():
        return False
    data = json.loads(root.read_text(encoding="utf-8"))
    meta = json.loads((draft_dir / "draft_meta_info.json").read_text(encoding="utf-8"))
    store = data.setdefault("all_draft_store", [])
    if any(d.get("draft_fold_path") == meta["draft_fold_path"] for d in store):
        return False
    backup = root.with_name(f"root_meta_info.json.scriptsync-{time.strftime('%Y%m%d_%H%M%S')}.bak")
    shutil.copy2(root, backup)
    template = dict(store[0]) if store else {}
    template.update({
        "draft_cover": "",
        "draft_fold_path": meta["draft_fold_path"],
        "draft_id": meta["draft_id"],
        "draft_json_file": (draft_dir / "draft_content.json").as_posix(),
        "draft_name": meta["draft_name"],
        "draft_root_path": draft_dir.parent.as_posix(),
        "draft_timeline_materials_size": 0,
        "tm_draft_create": meta["tm_draft_create"],
        "tm_draft_modified": meta["tm_draft_modified"],
        "tm_duration": meta["tm_duration"],
    })
    store.insert(0, template)
    if isinstance(data.get("draft_ids"), int):
        data["draft_ids"] += 1
    root.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    log.info("Registered draft in root_meta_info.json (backup: %s)", backup.name)
    return True


def export_capcut(timeline: Timeline, drafts_dir: str | Path, config: Optional[Config] = None,
                  draft_name: Optional[str] = None, register: bool = False) -> Path:
    """Create a new CapCut draft for the timeline.

    Args:
        timeline: Timeline to export.
        drafts_dir: CapCut drafts folder (contains one sub-folder per project).
        config: Effects, copy-media and subtitle options.
        draft_name: Base name; a timestamp is appended to keep it unique.
        register: Also add the draft to root_meta_info.json (backup is made first).

    Returns:
        Path of the new draft folder.

    Raises:
        CapCutExportError: On any failure (the partial draft is deleted).
    """
    config = config or Config()
    drafts_dir = Path(drafts_dir)
    if not drafts_dir.is_dir():
        raise CapCutExportError(f"CapCut drafts folder not found: {drafts_dir}. Set it with --capcut-drafts-dir.")
    try:
        import pyJianYingDraft as draft
    except ImportError as exc:
        raise CapCutExportError("pyJianYingDraft is not installed: pip install pyJianYingDraft") from exc

    name = unique_draft_name(drafts_dir, draft_name or f"ScriptSync_{Path(timeline.audio_path).stem}")
    draft_dir = drafts_dir / name
    st = timeline.settings
    try:
        folder = draft.DraftFolder(str(drafts_dir))
        script = folder.create_draft(name, st.width, st.height, st.fps, allow_replace=False)
        media_dir = draft_dir / "ScriptSync_media"
        media_dir.mkdir()
        copied: dict[Path, Path] = {}

        def media(path: Path) -> Path:
            return _copy_media(path, media_dir, copied) if config.copy_media_into_draft else path.resolve()

        total_us = seconds_to_us(timeline.duration)
        video_track = script.append_track(draft.TrackSpec(draft.TrackType.video, "images"))
        audio_track = script.append_track(draft.TrackSpec(draft.TrackType.audio, "voice-over"))

        audio_material = draft.AudioMaterial(str(media(Path(timeline.audio_path))))
        audio_us = min(audio_material.duration, total_us)
        script.add_segment(draft.AudioSegment(audio_material, draft.Timerange(0, audio_us)), audio_track)

        materials: dict[str, object] = {}
        bounds = segment_bounds_us([s.start for s in timeline.segments], timeline.duration)
        transition_us = seconds_to_us(config.transition_seconds)
        for i, (seg, (start_us, dur_us)) in enumerate(zip(timeline.segments, bounds)):
            if dur_us <= 0:
                raise CapCutExportError(f"Segment for part {seg.part_index} has zero length")
            src = Path(seg.image_path) if seg.image_path else black_image(media_dir, st.width, st.height)
            if not src.is_file():
                raise CapCutExportError(f"Image not found: {src}")
            key = str(src.resolve())
            if key not in materials:
                usable = ensure_editor_compatible(src, media_dir / "converted")
                materials[key] = draft.VideoMaterial(str(media(usable)))
            material = materials[key]

            scale = 1.0
            if st.fit_mode is FitMode.fill and seg.image_path:
                scale = _fill_scale(material.width, material.height, st.width, st.height)
            segment = draft.VideoSegment(material, draft.Timerange(start_us, dur_us),
                                         clip_settings=draft.ClipSettings(scale_x=scale, scale_y=scale))
            if st.fit_mode is FitMode.blur_background:
                segment.add_background_filling("blur", 0.0625)
            if config.zoom and seg.image_path:
                segment.add_keyframe(draft.KeyframeProperty.uniform_scale, 0, scale)
                segment.add_keyframe(draft.KeyframeProperty.uniform_scale, dur_us, scale * (1 + config.zoom_amount))
            if config.transitions and i + 1 < len(timeline.segments):
                segment.add_transition(draft.TransitionType.叠化, duration=min(transition_us, dur_us // 2))
            script.add_segment(segment, video_track)

        if config.subtitles:
            srt_path = export_srt(timeline, draft_dir / "ScriptSync_subtitles.srt", config.subtitle_max_chars)
            script.import_srt(str(srt_path), "subtitles")

        script.save()
        _patch_content(draft_dir, drafts_dir)
        _write_meta(draft_dir, name, total_us)
        if register:
            register_in_root_meta(draft_dir)
    except Exception as exc:
        if draft_dir.is_dir() and draft_dir.parent == drafts_dir:
            shutil.rmtree(draft_dir, ignore_errors=True)  # only ever the folder created above
        if isinstance(exc, CapCutExportError):
            raise
        raise CapCutExportError(f"CapCut export failed ({version_banner()}): {type(exc).__name__}: {exc}") from exc

    log.info("CapCut draft created: %s", draft_dir)
    return draft_dir


def verify_draft(draft_dir: str | Path) -> dict:
    """Read a written draft back and report its tracks (used by tests and `scriptsync doctor`)."""
    content = json.loads((Path(draft_dir) / "draft_content.json").read_text(encoding="utf-8"))
    tracks = {}
    for track in content["tracks"]:
        segs = [(s["target_timerange"]["start"], s["target_timerange"]["duration"]) for s in track["segments"]]
        tracks[track.get("name") or track["type"]] = {"type": track["type"], "segments": segs}
    return {"duration": content["duration"], "fps": content["fps"], "canvas": content["canvas_config"], "tracks": tracks}
