"""Headless smoke test of the Streamlit review screen."""

from pathlib import Path

import pytest

pytest.importorskip("streamlit")
from streamlit.testing.v1 import AppTest  # noqa: E402

from .test_exporters import make_timeline  # noqa: E402

PAGE = str(Path(__file__).resolve().parents[1] / "scriptsync" / "review_ui.py")


def test_open_timeline_edit_and_save(tmp_path: Path):
    tl = make_timeline(tmp_path)
    tl.images_dir = str(tmp_path)
    tl.segments[1].needs_review = True
    path = tl.save(tmp_path / "timeline.json")

    at = AppTest.from_file(PAGE, default_timeout=60)
    at.run()
    assert not at.exception
    assert len(at.get("file_uploader")) == 3                       # upload page: voice, script, images
    assert any(b.label == "Match images to the voice" for b in at.button)
    at.sidebar.text_input[0].set_value(str(path)).run()
    at.sidebar.button[0].click().run()
    assert not at.exception, at.exception
    assert at.metric[0].value == "3"     # parts
    assert at.metric[2].value == "1"     # needs review

    save =next(b for b in at.button if b.label == "Save timeline.json")
    save.click().run()
    assert not at.exception
    assert any("Saved" in s.value for s in at.success)
