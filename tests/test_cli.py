from pathlib import Path

from typer.testing import CliRunner

from scriptsync.cli import app
from scriptsync.config import Config, load_config

from .test_exporters import make_timeline

runner = CliRunner()


def test_export_srt_and_capcut(tmp_path: Path):
    tl = make_timeline(tmp_path)
    path = tl.save(tmp_path / "timeline.json")
    res = runner.invoke(app, ["export", str(path), "--target", "srt"])
    assert res.exit_code == 0, res.output
    assert (tmp_path / "tone.srt").is_file()

    drafts = tmp_path / "drafts"
    drafts.mkdir()
    res = runner.invoke(app, ["export", str(path), "--target", "capcut", "--capcut-drafts-dir", str(drafts)])
    assert res.exit_code == 0, res.output
    assert len(list(drafts.iterdir())) == 1


def test_friendly_errors(tmp_path: Path):
    res = runner.invoke(app, ["export", str(tmp_path / "missing.json")])
    assert res.exit_code == 1
    assert "Timeline file not found" in res.output
    res = runner.invoke(app, ["align", "--audio", str(tmp_path / "x.mp3"), "--script", "s.docx", "--images", "."])
    assert res.exit_code == 1
    assert "not found" in res.output


def test_config_yaml_env_and_flags(tmp_path: Path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "config.yaml").write_text("model: small\nfit-mode: fill\nlanguage: auto\nfps: 25\n", encoding="utf-8")
    monkeypatch.setenv("SCRIPTSYNC_FPS", "24")
    cfg = load_config()
    assert (cfg.model, cfg.fit_mode.value, cfg.language, cfg.fps) == ("small", "fill", None, 24)
    assert cfg.merged(model="large-v3", zoom=None).model == "large-v3"
    assert Config().language == "en"
