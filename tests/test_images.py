from pathlib import Path

from PIL import Image

from scriptsync.images import map_images_to_parts, parse_image_name, render_frame, scan_images
from scriptsync.models import FitMode


def _touch_images(folder: Path, names: list[str]) -> None:
    for name in names:
        Image.new("RGB", (40, 20), (200, 10, 10)).save(folder / name)


def test_parse_image_name():
    cases = {
        "1.jpg": (1, ""), "img_02.png": (2, ""), "Image 3.jpeg": (3, ""), "scene-7.webp": (7, ""),
        "3_a.jpg": (3, "a"), "3b.png": (3, "b"), "IMG_2024_5.jpg": (5, ""), "10.bmp": (10, ""),
    }
    for name, (number, sub) in cases.items():
        info = parse_image_name(name)
        assert info is not None, name
        assert (info.number, info.sub) == (number, sub), name
    assert parse_image_name("cover.jpg") is None
    assert parse_image_name("4 (1).jpg").is_copy


def test_scan_sorts_numerically(tmp_path: Path):
    _touch_images(tmp_path, ["10.jpg", "9.png", "1.jpeg", "2.webp", "cover.png", "11.bmp"])
    (tmp_path / "notes.txt").write_text("ignore me")
    images, unnumbered = scan_images(tmp_path)
    assert [i.number for i in images] == [1, 2, 9, 10, 11]
    assert [p.name for p in unnumbered] == ["cover.png"]


def test_mapping_report(tmp_path: Path):
    _touch_images(tmp_path, ["1.jpg", "2.jpg", "2 (1).jpg", "3_a.jpg", "3_b.jpg", "7.jpg"])
    images, unnumbered = scan_images(tmp_path)
    report = map_images_to_parts(images, [1, 2, 3, 4, 5], unnumbered)
    assert [p.name for p in report.by_part[3]] == ["3_a.jpg", "3_b.jpg"]
    assert report.by_part[2][0].name == "2.jpg"
    assert report.missing == [4, 5]
    assert [p.name for p in report.extra] == ["7.jpg"]
    assert [p.name for p in report.duplicates[2]] == ["2.jpg", "2 (1).jpg"]
    text = "\n".join(report.summary_lines())
    assert "Missing images for parts: 4-5" in text


def test_render_frame_sizes(tmp_path: Path):
    src = tmp_path / "1.png"
    Image.new("RGB", (400, 100), (255, 255, 255)).save(src)
    for mode in FitMode:
        out = render_frame(src, tmp_path / "frames", 320, 180, mode)
        with Image.open(out) as img:
            assert img.size == (320, 180)
    with Image.open(render_frame(src, tmp_path / "frames", 320, 180, FitMode.fit)) as img:
        assert img.getpixel((160, 2))[0] < 20      # letterbox bar is black
        assert img.getpixel((160, 90))[0] > 230    # image in the middle
    black = render_frame(None, tmp_path / "frames", 320, 180, FitMode.fit)
    with Image.open(black) as img:
        assert img.getpixel((10, 10)) == (0, 0, 0)
