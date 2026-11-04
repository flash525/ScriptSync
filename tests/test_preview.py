from pathlib import Path

from PIL import Image

from scriptsync.media import audio_duration
from scriptsync.preview import file_url, prepare_preview

from .test_exporters import make_timeline


def test_prepare_preview(tmp_path: Path):
    tl = make_timeline(tmp_path)
    tl.segments[1].image_path = None
    static = tmp_path / "static"
    assets = prepare_preview(tl, static)
    assert audio_duration(assets.audio) == __import__("pytest").approx(3.0, abs=0.1)
    assert set(assets.frames) == {s.image_path for s in tl.segments}
    assert (assets.width, assets.height) == (960, 540)   # 16:9 canvas scaled to 960 wide
    with Image.open(assets.frames[None]) as img:
        assert img.size == (960, 540) and img.getpixel((5, 5)) == (0, 0, 0)

    url = file_url(assets.audio, True, static)
    assert url.startswith("/app/static/preview/") and url.endswith("/audio.mp3")
    assert file_url(assets.frames[None], False, static).startswith("data:image/jpeg;base64,")

    again = prepare_preview(tl, static)                   # reused, not rebuilt
    assert again.audio.stat().st_mtime_ns == assets.audio.stat().st_mtime_ns
