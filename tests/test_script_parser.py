from pathlib import Path

import pytest

from scriptsync.script_parser import ScriptError, parse_script, split_heading
from scriptsync.text import normalize_text, tokenize


def test_heading_mode_part_colon(docx_factory):
    path = docx_factory([
        "My video title",
        "Part 1:",
        "The ocean covers most of the planet.",
        "It is deep.",
        "Part 2:",
        "Clouds form when water vapour cools.",
        "PART 3: Rain falls back to earth.",
    ])
    parts = parse_script(path)
    assert [p.index for p in parts] == [1, 2, 3]
    assert parts[0].text == "The ocean covers most of the planet. It is deep."
    assert parts[0].label == "Part 1:"
    assert parts[2].text == "Rain falls back to earth."


def test_heading_mode_scene_and_numbers():
    lines = ["Scene 1", "alpha beta", "2. gamma delta", "1. not a heading inside part two", "3) epsilon"]
    parts = split_heading(lines)
    assert [p.index for p in parts] == [1, 2, 3]
    assert parts[1].text == "gamma delta 1. not a heading inside part two"
    assert parts[2].text == "epsilon"


def test_heading_mode_german_labels():
    parts = split_heading(["Teil 1:", "Das Wasser ist immer in Bewegung.", "Szene 2: Die Sonne wärmt das Meer."])
    assert [(p.index, p.text) for p in parts] == [(1, "Das Wasser ist immer in Bewegung."), (2, "Die Sonne wärmt das Meer.")]


def test_heading_mode_rejects_decreasing_numbers():
    with pytest.raises(ScriptError):
        split_heading(["Part 2", "a", "Part 1", "b"])


def test_heading_custom_regex():
    parts = split_heading(["## 1", "hello", "## 2", "world"], heading_regex=r"^##\s*(\d+)")
    assert [(p.index, p.text) for p in parts] == [(1, "hello"), (2, "world")]


def test_paragraph_mode(docx_factory):
    path = docx_factory(["First paragraph.", "", "Second paragraph.", "Third."])
    parts = parse_script(path, mode="paragraph")
    assert [p.text for p in parts] == ["First paragraph.", "Second paragraph.", "Third."]
    assert [p.index for p in parts] == [1, 2, 3]


def test_separator_mode(docx_factory):
    path = docx_factory(["one a", "one b", "---", "two", "###", "---", "three"])
    parts = parse_script(path, mode="separator", separator="---")
    assert [p.text for p in parts] == ["one a one b", "two ###", "three"]


def test_empty_and_unreadable(docx_factory, tmp_path: Path):
    with pytest.raises(ScriptError, match="empty"):
        parse_script(docx_factory([]))
    bad = tmp_path / "bad.docx"
    bad.write_bytes(b"not a zip")
    with pytest.raises(ScriptError, match="not a valid .docx"):
        parse_script(bad)
    with pytest.raises(ScriptError, match="not found"):
        parse_script(tmp_path / "missing.docx")


def test_no_headings_gives_hint(docx_factory):
    with pytest.raises(ScriptError, match="parts-mode paragraph"):
        parse_script(docx_factory(["just text", "more text"]))


def test_normalize_basic():
    assert normalize_text("  Hello, WORLD!  It's   “great” — isn't it? ") == "hello world its great isnt it"
    assert tokenize("Well-known e.g. 3.5%") == ["well", "known", "e", "g", "3", "5"]


def test_normalize_nfkc_and_fullwidth():
    assert normalize_text("ＡＢＣ ﬁne") == "abc fine"


def test_normalize_german():
    assert normalize_text("Größe, Übermäßig! STRASSE") == "grösse übermässig strasse"
    assert normalize_text("Straße") == normalize_text("STRASSE")   # ß and SS match


def test_english_only_model_switches_for_other_languages():
    from scriptsync.transcriber import model_for_language

    assert model_for_language("small.en", "de") == "small"
    assert model_for_language("medium.en", None) == "medium"
    assert model_for_language("small.en", "en") == "small.en"
    assert model_for_language("large-v3", "de") == "large-v3"


def test_normalize_preserves_non_latin():
    urdu = "‏یہ ایک مثال ہے۔"  # with RLM mark and Urdu full stop
    assert normalize_text(urdu) == "یہ ایک مثال ہے"
    hindi = "नमस्ते, दुनिया!"
    assert normalize_text(hindi) == "नमस्ते दुनिया"  # virama / vowel signs kept
    arabic = "مـرحـبا بالعالم"  # tatweel removed
    assert normalize_text(arabic) == "مرحبا بالعالم"
