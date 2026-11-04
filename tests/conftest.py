from __future__ import annotations

from pathlib import Path

import docx
import pytest


def make_docx(path: Path, paragraphs: list[str]) -> Path:
    """Write a .docx with one paragraph per list item."""
    document = docx.Document()
    for text in paragraphs:
        document.add_paragraph(text)
    document.save(str(path))
    return path


@pytest.fixture
def docx_factory(tmp_path: Path):
    def factory(paragraphs: list[str], name: str = "script.docx") -> Path:
        return make_docx(tmp_path / name, paragraphs)

    return factory
