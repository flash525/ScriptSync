import json
from pathlib import Path

import pytest

from scriptsync.config import Config
from scriptsync.exporters.capcut import CapCutExportError, export_capcut, unique_draft_name, verify_draft
from scriptsync.models import FitMode
from scriptsync.timeline import seconds_to_us

from .test_exporters import make_timeline


@pytest.fixture
def drafts(tmp_path: Path) -> Path:
    d = tmp_path / "drafts"
    d.mkdir()
    (d / "My existing project").mkdir()
    (d / "My existing project" / "draft_content.json").write_text("{}", encoding="utf-8")
    return d


def test_export_basic(tmp_path: Path, drafts: Path):
    tl = make_timeline(tmp_path, starts=(0.0, 1.0000004, 2.2333333), duration=3.0)
    draft_dir = export_capcut(tl, drafts, Config())
    assert draft_dir.parent == drafts and draft_dir.name.startswith("ScriptSync_tone_")
    assert (drafts / "My existing project" / "draft_content.json").read_text() == "{}"  # untouched

    info = verify_draft(draft_dir)
    assert info["canvas"]["width"] == 160 and info["fps"] == 10
    video = info["tracks"]["images"]["segments"]
    assert [s for s, _ in video] == [0, 1_000_000, 2_233_333]
    for (s1, d1), (s2, _) in zip(video, video[1:]):
        assert s1 + d1 == s2                      # no gaps, no overlaps
    assert video[-1][0] + video[-1][1] == seconds_to_us(3.0)
    audio = info["tracks"]["voice-over"]["segments"]
    assert audio[0][0] == 0 and abs(audio[0][1] - 3_000_000) < 50_000

    media = list((draft_dir / "ScriptSync_media").iterdir())
    assert {p.name for p in media} >= {"tone.wav", "1.png", "2.png", "3.png"}
    meta = json.loads((draft_dir / "draft_meta_info.json").read_text(encoding="utf-8"))
    assert meta["draft_name"] == draft_dir.name and meta["tm_duration"] == 3_000_000


def test_draft_claims_to_be_from_installed_capcut(tmp_path: Path, drafts: Path):
    real_platform = {"os": "windows", "os_version": "10.0.26200", "app_id": 359289, "app_version": "9.5.0",
                     "app_source": "cc", "device_id": "abc", "hard_disk_id": "", "mac_address": "x"}
    (drafts / "My existing project" / "draft_content.json").write_text(
        json.dumps({"platform": real_platform, "last_modified_platform": real_platform}), encoding="utf-8")
    draft_dir = export_capcut(make_timeline(tmp_path), drafts, Config())
    content = json.loads((draft_dir / "draft_content.json").read_text(encoding="utf-8"))
    assert content["platform"] == real_platform and content["last_modified_platform"] == real_platform
    paths = [m["path"] for kind in ("videos", "audios") for m in content["materials"][kind]]
    assert paths and all("\\" not in p for p in paths)
    meta = json.loads((draft_dir / "draft_meta_info.json").read_text(encoding="utf-8"))
    assert "\\" not in meta["draft_root_path"] and "\\" not in meta["draft_fold_path"]


def test_export_without_reference_uses_capcut_platform(tmp_path: Path):
    drafts = tmp_path / "CapCut" / "drafts"
    drafts.mkdir(parents=True)
    content = json.loads((export_capcut(make_timeline(tmp_path), drafts, Config()) / "draft_content.json")
                         .read_text(encoding="utf-8"))
    assert content["platform"]["app_source"] == "cc" and content["platform"]["app_id"] == 359289


def test_export_with_effects_and_black_frame(tmp_path: Path, drafts: Path):
    tl = make_timeline(tmp_path)
    tl.settings.fit_mode = FitMode.fill
    tl.segments[1].image_path = None
    cfg = Config(zoom=True, transitions=True, subtitles=True, subtitle_max_chars=10)
    draft_dir = export_capcut(tl, drafts, cfg, draft_name="effects test")
    content = json.loads((draft_dir / "draft_content.json").read_text(encoding="utf-8"))
    assert len(content["materials"]["transitions"]) == 2
    assert any(t["type"] == "text" for t in content["tracks"])
    video = next(t for t in content["tracks"] if t["type"] == "video")
    assert video["segments"][0]["common_keyframes"]
    assert any(p.name.startswith("black_") for p in (draft_dir / "ScriptSync_media").iterdir())


def test_unique_names_and_failure_cleanup(tmp_path: Path, drafts: Path):
    first = unique_draft_name(drafts, "Same")
    (drafts / first).mkdir()
    assert unique_draft_name(drafts, "Same") == first + "_2"

    tl = make_timeline(tmp_path)
    tl.segments[1].image_path = str(tmp_path / "missing.png")
    before = set(p.name for p in drafts.iterdir())
    with pytest.raises(CapCutExportError, match="Image not found"):
        export_capcut(tl, drafts, Config())
    assert set(p.name for p in drafts.iterdir()) == before   # partial draft removed

    with pytest.raises(CapCutExportError, match="not found"):
        export_capcut(tl, tmp_path / "nope", Config())
