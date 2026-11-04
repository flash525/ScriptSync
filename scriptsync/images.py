"""Find numbered images, map them to script parts and normalize formats."""

from __future__ import annotations

import hashlib
import logging
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

from PIL import Image, ImageFilter, ImageOps

from .models import FitMode

log = logging.getLogger(__name__)

IMAGE_EXTENSIONS = {".jpg", ".jpeg", ".jfif", ".png", ".webp", ".bmp"}

# <anything><number>[<sep><letter>][ (copy)] at the end of the stem:
#   1, 02, img_02, Image 3, scene-7, 3_a, 3b, 3 (1)
_NAME_RE = re.compile(r"^(?P<pre>.*?)(?P<num>\d+)(?:[ _\-.]?(?P<sub>[a-zA-Z]))?(?P<copy>\s*\(\d+\))?$")


@dataclass(frozen=True)
class ImageInfo:
    """A numbered image file."""

    path: Path
    number: int
    sub: str = ""          # "a", "b"... for multiple images in one part
    is_copy: bool = False  # Windows-style "3 (1).jpg"

    @property
    def sort_key(self) -> tuple[int, str, bool, str]:
        return (self.number, self.sub, self.is_copy, self.path.name.lower())


@dataclass
class ImageReport:
    """Result of mapping images to parts."""

    by_part: dict[int, list[Path]] = field(default_factory=dict)
    missing: list[int] = field(default_factory=list)
    extra: list[Path] = field(default_factory=list)
    duplicates: dict[int, list[Path]] = field(default_factory=dict)
    unnumbered: list[Path] = field(default_factory=list)

    def summary_lines(self) -> list[str]:
        """Human-readable problems (empty when everything maps cleanly)."""
        lines: list[str] = []
        if self.missing:
            lines.append(f"Missing images for parts: {_ranges(self.missing)}")
        if self.extra:
            lines.append("Extra images (no matching part): " + ", ".join(p.name for p in self.extra))
        for number, paths in sorted(self.duplicates.items()):
            lines.append(f"Duplicate images for number {number}: " + ", ".join(p.name for p in paths) + " (using the first)")
        if self.unnumbered:
            lines.append("Images without a number (ignored): " + ", ".join(p.name for p in self.unnumbered))
        return lines


def _ranges(numbers: list[int]) -> str:
    """Compress [1,2,3,7] into '1-3, 7'."""
    out: list[str] = []
    nums = sorted(numbers)
    i = 0
    while i < len(nums):
        j = i
        while j + 1 < len(nums) and nums[j + 1] == nums[j] + 1:
            j += 1
        out.append(str(nums[i]) if i == j else f"{nums[i]}-{nums[j]}")
        i = j + 1
    return ", ".join(out)


def parse_image_name(path: str | Path) -> Optional[ImageInfo]:
    """Extract the part number (and optional sub-letter) from an image file name.

    Examples: '1.jpg' -> 1, 'img_02.png' -> 2, 'Image 3.jpeg' -> 3, '3_a.jpg' -> 3/'a'.
    Returns None when the name contains no number.
    """
    path = Path(path)
    m = _NAME_RE.match(path.stem.strip())
    if not m:
        return None
    return ImageInfo(path=path, number=int(m.group("num")), sub=(m.group("sub") or "").lower(),
                     is_copy=bool(m.group("copy")))


def ocr_number(path: Path) -> Optional[int]:
    """Read a number printed inside an image using pytesseract (optional dependency)."""
    try:
        import pytesseract
    except ImportError:
        log.warning("OCR fallback requested but pytesseract is not installed (pip install pytesseract)")
        return None
    try:
        with Image.open(path) as img:
            text = pytesseract.image_to_string(img.convert("L"), config="--psm 6 -c tessedit_char_whitelist=0123456789")
    except Exception as exc:  # tesseract binary missing, unreadable image, ...
        log.warning("OCR failed for %s: %s", path.name, exc)
        return None
    digits = re.findall(r"\d+", text)
    return int(digits[0]) if digits else None


def scan_images(folder: str | Path, ocr_fallback: bool = False) -> tuple[list[ImageInfo], list[Path]]:
    """List numbered images in a folder, sorted numerically.

    Returns:
        (numbered images sorted by number/sub-letter, files without a number)
    """
    folder = Path(folder)
    if not folder.is_dir():
        raise FileNotFoundError(f"Images folder not found: {folder}")
    infos: list[ImageInfo] = []
    unnumbered: list[Path] = []
    for path in folder.iterdir():
        if not path.is_file() or path.suffix.lower() not in IMAGE_EXTENSIONS:
            continue
        info = parse_image_name(path)
        if info is None and ocr_fallback:
            number = ocr_number(path)
            info = ImageInfo(path=path, number=number) if number is not None else None
        if info is None:
            unnumbered.append(path)
        else:
            infos.append(info)
    infos.sort(key=lambda i: i.sort_key)
    return infos, sorted(unnumbered)


def map_images_to_parts(images: list[ImageInfo], part_indices: list[int],
                        unnumbered: Optional[list[Path]] = None) -> ImageReport:
    """Map image N to part N.

    Several images with different sub-letters (3_a, 3_b) all belong to part 3. Images with the
    same number and sub-letter are duplicates; the first (non-copy, alphabetical) one wins.
    """
    report = ImageReport(unnumbered=list(unnumbered or []))
    wanted = set(part_indices)
    seen: dict[tuple[int, str], Path] = {}
    for info in images:
        if info.number not in wanted:
            report.extra.append(info.path)
            continue
        key = (info.number, info.sub)
        if key in seen:
            report.duplicates.setdefault(info.number, [seen[key]]).append(info.path)
            continue
        seen[key] = info.path
        report.by_part.setdefault(info.number, []).append(info.path)
    report.missing = [i for i in part_indices if i not in report.by_part]
    return report


def _fit_image(img: Image.Image, width: int, height: int, mode: FitMode) -> Image.Image:
    """Place an image on a width x height canvas according to the fit mode."""
    img = ImageOps.exif_transpose(img).convert("RGB")
    if mode is FitMode.fill:
        return ImageOps.fit(img, (width, height), Image.LANCZOS)
    contained = ImageOps.contain(img, (width, height), Image.LANCZOS)
    if mode is FitMode.blur_background:
        canvas = ImageOps.fit(img, (width, height), Image.LANCZOS).filter(ImageFilter.GaussianBlur(radius=max(width, height) // 40))
    else:
        canvas = Image.new("RGB", (width, height), (0, 0, 0))
    canvas.paste(contained, ((width - contained.width) // 2, (height - contained.height) // 2))
    return canvas


def render_frame(src: Optional[str | Path], out_dir: str | Path, width: int, height: int, mode: FitMode) -> Path:
    """Render an image (or a black frame when src is None) to an exact-size JPEG, cached by content.

    Used by the FFmpeg exporter so every concat input has identical size and codec.
    """
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    if src is None:
        target = out_dir / f"black_{width}x{height}.jpg"
        if not target.exists():
            Image.new("RGB", (width, height), (0, 0, 0)).save(target, quality=95)
        return target
    src = Path(src)
    stat = src.stat()
    key = hashlib.sha1(f"{src.resolve()}|{stat.st_size}|{stat.st_mtime_ns}|{width}x{height}|{mode.value}".encode()).hexdigest()[:16]
    target = out_dir / f"{src.stem}_{key}.jpg"
    if not target.exists():
        with Image.open(src) as img:
            _fit_image(img, width, height, mode).save(target, quality=95)
    return target


def ensure_editor_compatible(src: str | Path, out_dir: str | Path) -> Path:
    """Convert formats CapCut may not import (webp, bmp, CMYK/palette JPEG) to PNG; return a usable path."""
    src = Path(src)
    if src.suffix.lower() in (".jpg", ".jpeg", ".png"):
        with Image.open(src) as img:
            if img.mode in ("RGB", "RGBA", "L", "LA", "P") or src.suffix.lower() == ".png":
                return src
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    target = out_dir / f"{src.stem}.png"
    with Image.open(src) as img:
        ImageOps.exif_transpose(img).convert("RGBA").save(target)
    return target


def black_image(out_dir: str | Path, width: int, height: int) -> Path:
    """Return a path to a black PNG of the given size (for 'black frame' segments in CapCut)."""
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    target = out_dir / f"black_{width}x{height}.png"
    if not target.exists():
        Image.new("RGB", (width, height), (0, 0, 0)).save(target)
    return target


def image_size(path: str | Path) -> tuple[int, int]:
    """Return (width, height) after EXIF orientation is applied."""
    with Image.open(path) as img:
        return ImageOps.exif_transpose(img).size
