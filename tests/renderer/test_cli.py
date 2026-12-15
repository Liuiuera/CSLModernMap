"""Exercise the CLI through its public responses and actual writers."""
import json
from pathlib import Path
import pytest

from csmodernmap import cli

ROOT = Path(__file__).resolve().parents[2]
CITY = ROOT / "tests/fixtures/tiny-city.cmm"


@pytest.fixture
def invoke(capsys):
    def call(*args, status=0):
        code = cli.main([*map(str, args), "--json"])
        captured = capsys.readouterr()
        assert captured.out.count("\n") == 1
        result = json.loads(captured.out)
        assert code == status, (result, captured.err)
        assert result["schemaVersion"] == 1
        assert result["ok"] is (status == 0)
        assert isinstance(result["warnings"], list)
        return result
    return call


def test_html_writer_reports_missing_assets_without_replacing_file(invoke, tmp_path, monkeypatch):
    monkeypatch.setattr("csmodernmap.web_export_v2.resource_dir", lambda name: tmp_path)
    target = tmp_path / "keep.html"
    target.write_bytes(b"existing")
    result = invoke("export", CITY, "-o", target, "--overwrite", status=5)
    assert result["error"]["code"] == "VIEWER_ASSETS_MISSING"
    assert target.read_bytes() == b"existing"


def test_collision_overwrite_and_input_protection(tmp_path, invoke, monkeypatch):
    source = tmp_path / "copy.cmm"
    source.write_bytes(CITY.read_bytes())
    target = tmp_path / "map.png"
    target.hardlink_to(source)
    args = ["export", source, "-o", target, "--size", 512]
    assert invoke(*args, "--overwrite", status=4)["error"]["code"] == "INPUT_IS_OUTPUT"
    target.unlink()
    from csmodernmap.cli import export
    original = export.export_png

    def concurrent_write(image, path):
        target.write_bytes(b"newer")
        return original(image, path)

    monkeypatch.setattr(export, "export_png", concurrent_write)
    assert invoke(*args, status=4)["error"]["code"] == "OUTPUT_EXISTS"
    assert invoke(*args, "--dry-run", status=4)["error"]["code"] == "OUTPUT_EXISTS"
    assert target.read_bytes() == b"newer"
    assert invoke(*args, "--overwrite")["data"]["status"] == "written"
    assert target.read_bytes().startswith(b"\x89PNG") and source.read_bytes() == CITY.read_bytes()
    assert not list(tmp_path.glob(".csl-*"))


@pytest.mark.parametrize("exc,status", [(KeyboardInterrupt, 130), (RuntimeError, 5), (OSError, 4)])
def test_failed_delivery_preserves_old_file(invoke, monkeypatch, tmp_path, exc, status):
    target = tmp_path / "old.png"
    target.write_bytes(b"previous")

    def interrupt(image, path):
        Path(path).write_bytes(b"partial")
        raise exc()

    monkeypatch.setattr("csmodernmap.cli.export.export_png", interrupt)
    invoke("export", CITY, "-o", target, "--size", 512, "--overwrite", status=status)
    assert target.read_bytes() == b"previous" and not list(tmp_path.glob(".csl-*"))
