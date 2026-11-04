"""Read a .docx script and split it into numbered parts."""

from __future__ import annotations

import logging
import re
import zipfile
from pathlib import Path
from typing import Iterable, Optional

from .config import PartsMode
from .models import Part

log = logging.getLogger(__name__)

# "Part 1", "Part 1:", "PART 12 -", "Scene 3", "Section 2", "Chapter 4" (label word required)
_LABELED_HEADING = re.compile(
    r"^\s*(?:part|scene|section|chapter|segment|teil|szene|abschnitt|kapitel)\s*[#№]?\s*(\d+)\s*[:.\-–—)]?\s*(.*)$",
    re.IGNORECASE,
)
# "1." or "1)" at the start of a line; accepted only when the number is the expected next part
_NUMBERED_HEADING = re.compile(r"^\s*(\d+)\s*[.)]\s*(.*)$")


class ScriptError(Exception):
    """Raised when the script cannot be read or split into parts."""


def read_docx_lines(path: str | Path) -> list[str]:
    """Return the text lines of a .docx file (paragraphs, soft line breaks split, tables included).

    Args:
        path: Path to the .docx file.

    Raises:
        ScriptError: If the file is missing or is not a readable .docx.
    """
    path = Path(path)
    if not path.is_file():
        raise ScriptError(f"Script file not found: {path}")
    if path.suffix.lower() == ".txt":
        return path.read_text(encoding="utf-8-sig").splitlines()
    if path.suffix.lower() != ".docx":
        raise ScriptError(f"Script must be a .docx (or .txt) file, got: {path.name}")
    import docx  # python-docx
    from docx.opc.exceptions import PackageNotFoundError

    try:
        document = docx.Document(str(path))
    except (PackageNotFoundError, zipfile.BadZipFile, KeyError, ValueError) as exc:
        raise ScriptError(
            f"Could not read {path.name}: it is not a valid .docx file. "
            "Re-save it from Word as 'Word Document (*.docx)'. (.doc files are not supported.)"
        ) from exc

    lines: list[str] = []
    for paragraph in document.paragraphs:
        lines.extend(paragraph.text.split("\n"))
        lines.append("")  # paragraph boundary, used by paragraph mode
    for table in document.tables:
        for row in table.rows:
            for cell in row.cells:
                lines.extend(cell.text.split("\n"))
                lines.append("")
    return lines


def _clean(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip()


def split_heading(lines: Iterable[str], heading_regex: Optional[str] = None) -> list[Part]:
    """Split lines into parts at headings like 'Part 1:', 'Scene 2' or '3.'.

    Labeled headings (Part/Scene/Section/Chapter N) always start a new part. Bare numbered
    lines ("3." / "3)") only start a part when 3 is the next expected number, so numbered
    lists inside a part are not mistaken for headings. Text before the first heading is ignored.
    """
    custom = re.compile(heading_regex, re.IGNORECASE) if heading_regex else None
    parts: list[Part] = []
    current_label: Optional[str] = None
    current_num = 0
    buffer: list[str] = []
    preamble: list[str] = []

    def flush() -> None:
        if current_label is not None:
            parts.append(Part(index=current_num, text=_clean(" ".join(buffer)), label=current_label))

    for raw in lines:
        line = raw.strip()
        if not line:
            continue
        number: Optional[int] = None
        rest = ""
        if custom:
            m = custom.match(line)
            if m:
                number, rest = int(m.group(1)), line[m.end():]
        else:
            m = _LABELED_HEADING.match(line)
            if m:
                number, rest = int(m.group(1)), m.group(2)
            else:
                m = _NUMBERED_HEADING.match(line)
                if m and int(m.group(1)) == current_num + 1:
                    number, rest = int(m.group(1)), m.group(2)
        if number is not None:
            flush()
            if parts and number <= parts[-1].index:
                raise ScriptError(
                    f"Part numbers must increase: found '{line[:40]}' after part {parts[-1].index}."
                )
            if number != current_num + 1:
                log.warning("Part numbering jumps from %d to %d", current_num, number)
            current_label, current_num, buffer = line[: len(line) - len(rest)].strip(), number, []
            if rest.strip():
                buffer.append(rest)
        elif current_label is None:
            preamble.append(line)
        else:
            buffer.append(line)
    flush()
    if preamble:
        log.warning("Ignored %d line(s) before the first part heading (e.g. %r)", len(preamble), preamble[0][:50])
    return parts


def split_paragraphs(lines: Iterable[str]) -> list[Part]:
    """Treat every non-empty paragraph (blank-line separated block) as one part."""
    parts: list[Part] = []
    block: list[str] = []
    for raw in list(lines) + [""]:
        if raw.strip():
            block.append(raw.strip())
        elif block:
            parts.append(Part(index=len(parts) + 1, text=_clean(" ".join(block))))
            block = []
    return parts


def split_separator(lines: Iterable[str], separator: str) -> list[Part]:
    """Split parts at lines that consist of the separator marker (e.g. '---' or '###')."""
    parts: list[Part] = []
    block: list[str] = []
    sep = separator.strip()
    for raw in list(lines) + [sep]:
        if raw.strip() == sep:
            text = _clean(" ".join(block))
            if text:
                parts.append(Part(index=len(parts) + 1, text=text))
            block = []
        elif raw.strip():
            block.append(raw.strip())
    return parts


def parse_script(
    path: str | Path,
    mode: PartsMode | str = PartsMode.heading,
    separator: str = "---",
    heading_regex: Optional[str] = None,
) -> list[Part]:
    """Parse a script file into ordered parts.

    Args:
        path: .docx (or .txt) script.
        mode: heading, paragraph or separator.
        separator: Marker line for separator mode.
        heading_regex: Optional custom heading regex (first group = part number).

    Returns:
        Parts with 1-based indices, label removed from the text.

    Raises:
        ScriptError: If the file is unreadable or no parts are found.
    """
    mode = PartsMode(mode)
    lines = read_docx_lines(path)
    if not any(line.strip() for line in lines):
        raise ScriptError(f"The script {Path(path).name} is empty.")
    if mode is PartsMode.heading:
        parts = split_heading(lines, heading_regex)
    elif mode is PartsMode.paragraph:
        parts = split_paragraphs(lines)
    else:
        parts = split_separator(lines, separator)
    if not parts:
        hint = {
            PartsMode.heading: "No headings like 'Part 1:' were found. Try --parts-mode paragraph.",
            PartsMode.paragraph: "No non-empty paragraphs were found.",
            PartsMode.separator: f"No text found between '{separator}' markers.",
        }[mode]
        raise ScriptError(f"Could not find any parts in {Path(path).name}. {hint}")
    empty = [p.index for p in parts if not p.text]
    if empty:
        log.warning("Parts with no text (will be interpolated): %s", empty)
    log.info("Script: %d parts, %d words", len(parts), sum(p.word_count for p in parts))
    return parts
