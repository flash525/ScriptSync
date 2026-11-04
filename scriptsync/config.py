"""Configuration: defaults, config.yaml, .env and SCRIPTSYNC_* environment variables.

Precedence (highest first): CLI flags > environment variables > .env > config.yaml > defaults.
"""

from __future__ import annotations

import os
from enum import Enum
from pathlib import Path
from typing import Any, Optional

import yaml
from pydantic import BaseModel, Field

from .models import FitMode, ProjectSettings

ENV_PREFIX = "SCRIPTSYNC_"
USER_STATE_FILE = Path.home() / ".scriptsync" / "state.yaml"


class PartsMode(str, Enum):
    """How the script is split into parts."""

    heading = "heading"
    paragraph = "paragraph"
    separator = "separator"


class MissingImagePolicy(str, Enum):
    """What to do when a part has no image."""

    previous = "previous"
    black = "black"
    error = "error"


class Config(BaseModel):
    """All tunable settings with defaults."""

    # Script parsing
    parts_mode: PartsMode = PartsMode.heading
    separator: str = "---"
    heading_regex: Optional[str] = Field(
        None, description="Custom regex for part headings; must contain one capture group for the number"
    )

    # Transcription
    language: Optional[str] = "en"          # None / "auto" = auto-detect
    model: str = "medium"                   # tiny, base, small, medium, large-v3, *.en variants
    device: str = "auto"                    # auto, cpu, cuda
    compute_type: str = "auto"              # auto -> float16 on GPU, int8 on CPU
    beam_size: int = 5
    vad_filter: bool = True
    use_cache: bool = True

    # Alignment
    confidence_threshold: float = 0.70
    first_part_at_zero: bool = True
    anchor_words: int = 8
    min_segment_seconds: float = 0.2
    use_whisperx: bool = False

    # Images
    missing_image: MissingImagePolicy = MissingImagePolicy.previous
    ocr_fallback: bool = False

    # Output
    width: int = 1920
    height: int = 1080
    fps: int = 30
    fit_mode: FitMode = FitMode.fit

    # CapCut
    capcut_drafts_dir: Optional[str] = None
    copy_media_into_draft: bool = True
    transitions: bool = False
    transition_seconds: float = 0.5
    zoom: bool = False
    zoom_amount: float = 0.08
    subtitles: bool = False
    subtitle_max_chars: int = 80

    # FFmpeg
    video_crf: int = 20
    video_preset: str = "veryfast"
    audio_bitrate: str = "192k"

    def project_settings(self) -> ProjectSettings:
        """Return the output settings stored inside a Timeline."""
        return ProjectSettings(width=self.width, height=self.height, fps=self.fps, fit_mode=self.fit_mode)

    def merged(self, **overrides: Any) -> "Config":
        """Return a copy with non-None overrides applied (used for CLI flags)."""
        clean = {k: v for k, v in overrides.items() if v is not None}
        return Config.model_validate(normalize_language({**self.model_dump(), **clean}))


def _read_dotenv(path: Path) -> dict[str, str]:
    """Parse a minimal KEY=VALUE .env file."""
    values: dict[str, str] = {}
    if not path.is_file():
        return values
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        values[key.strip()] = value.strip().strip('"').strip("'")
    return values


def _env_overrides(env: dict[str, str]) -> dict[str, Any]:
    """Extract SCRIPTSYNC_* variables as config fields."""
    fields = Config.model_fields
    result: dict[str, Any] = {}
    for key, value in env.items():
        if not key.upper().startswith(ENV_PREFIX):
            continue
        name = key[len(ENV_PREFIX):].lower()
        if name in fields:
            result[name] = value
    return result


def load_config(path: Optional[str | Path] = None) -> Config:
    """Load configuration from config.yaml (or the given path), .env and environment variables.

    Args:
        path: Explicit config.yaml path. When omitted, ``./config.yaml`` is used if present.

    Returns:
        A validated Config.
    """
    data: dict[str, Any] = {}
    yaml_path = Path(path) if path else Path("config.yaml")
    if path and not yaml_path.is_file():
        raise FileNotFoundError(f"Config file not found: {yaml_path}")
    if yaml_path.is_file():
        loaded = yaml.safe_load(yaml_path.read_text(encoding="utf-8")) or {}
        if not isinstance(loaded, dict):
            raise ValueError(f"{yaml_path} must contain a mapping of settings")
        data.update({k.replace("-", "_"): v for k, v in loaded.items()})
    data.update(_env_overrides(_read_dotenv(Path(".env"))))
    data.update(_env_overrides(dict(os.environ)))
    return Config.model_validate(normalize_language(data))


def normalize_language(data: dict[str, Any]) -> dict[str, Any]:
    """Map 'auto'/'none'/'' language values to None (auto-detect)."""
    if "language" in data and str(data["language"]).strip().lower() in ("auto", "none", ""):
        data["language"] = None
    return data


def load_user_state() -> dict[str, Any]:
    """Read per-user state (e.g. the confirmed CapCut drafts folder)."""
    if USER_STATE_FILE.is_file():
        return yaml.safe_load(USER_STATE_FILE.read_text(encoding="utf-8")) or {}
    return {}


def save_user_state(state: dict[str, Any]) -> None:
    """Persist per-user state."""
    USER_STATE_FILE.parent.mkdir(parents=True, exist_ok=True)
    USER_STATE_FILE.write_text(yaml.safe_dump(state, allow_unicode=True), encoding="utf-8")
