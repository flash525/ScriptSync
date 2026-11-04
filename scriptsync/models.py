"""Data models shared by every stage of the pipeline."""

from __future__ import annotations

import json
from enum import Enum
from pathlib import Path
from typing import Optional

from pydantic import BaseModel, Field


class FitMode(str, Enum):
    """How an image is placed on a canvas of a different aspect ratio."""

    fit = "fit"                       # letterbox / pillarbox with black bars
    fill = "fill"                     # crop to fill the whole frame
    blur_background = "blur-background"  # fit, with a blurred copy behind it


class Part(BaseModel):
    """One numbered part of the script."""

    index: int = Field(..., ge=1, description="1-based part number; image N belongs to part N")
    text: str = Field(..., description="Script text of the part, without its label")
    label: str = Field("", description="Original label line, e.g. 'Part 1:'")

    @property
    def word_count(self) -> int:
        """Number of whitespace-separated words in the part text."""
        return len(self.text.split())


class Word(BaseModel):
    """A transcribed word with timestamps in seconds."""

    text: str
    start: float
    end: float
    probability: float = 1.0


class PartMatch(BaseModel):
    """Result of aligning one script part against the transcript."""

    part_index: int
    start: float
    end: float
    confidence: float = 0.0
    matched: bool = True
    start_word: Optional[int] = None
    end_word: Optional[int] = None
    note: str = ""


class Segment(BaseModel):
    """One image shown on the video track for a time range."""

    part_index: int
    start: float
    end: float
    image_path: Optional[str] = Field(None, description="None means a black frame")
    confidence: float = 1.0
    text: str = ""
    needs_review: bool = False
    sub_index: int = 0
    note: str = ""

    @property
    def duration(self) -> float:
        """Segment length in seconds."""
        return self.end - self.start


class ProjectSettings(BaseModel):
    """Output settings for exporters."""

    width: int = 1920
    height: int = 1080
    fps: int = 30
    fit_mode: FitMode = FitMode.fit


class Timeline(BaseModel):
    """Complete, editable description of the output video."""

    audio_path: str
    duration: float
    segments: list[Segment]
    settings: ProjectSettings = Field(default_factory=ProjectSettings)
    script_path: Optional[str] = None
    images_dir: Optional[str] = None
    version: int = 1

    def save(self, path: str | Path) -> Path:
        """Write the timeline as pretty-printed JSON and return the path."""
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(self.model_dump_json(indent=2), encoding="utf-8")
        return path

    @classmethod
    def load(cls, path: str | Path) -> "Timeline":
        """Load a timeline JSON file (possibly edited by hand)."""
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        return cls.model_validate(data)
