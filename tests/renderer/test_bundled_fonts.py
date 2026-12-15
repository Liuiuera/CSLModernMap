"""主题中的字体值只匹配系统字体族。"""
from pathlib import Path

import pytest

from csmodernmap import fonts


@pytest.mark.parametrize("reference", ["family", "filename", "absolute"])
def test_legacy_font_files_are_ignored(tmp_path, monkeypatch, reference):
    directory = tmp_path / "custom_fonts"
    directory.mkdir()
    path = directory / "Private.ttf"
    path.write_bytes(b"unreadable as font")
    monkeypatch.chdir(directory)
    monkeypatch.setattr(fonts, "_DEFAULT", "System")
    monkeypatch.setattr(fonts, "_system_families", lambda: {"system": "System"})
    monkeypatch.setattr(fonts, "_system_match",
                        lambda name, bold: (Path("system.ttc"), 2) if name == "System" else None)
    value = {"family": "Private", "filename": path.name, "absolute": str(path)}[reference]
    picker = fonts.FontPicker()
    assert picker.select(value) == "System"
    assert picker.options == [{"value": "System", "label": "System"}]
    assert fonts.resolve_font_face(value) == fonts.FontFace(Path("system.ttc"), 2, True)
    assert path.read_bytes() == b"unreadable as font"


def test_linux_system_collection_uses_family_weight_and_index(monkeypatch):
    from csmodernmap import _fonts_linux as linux

    records = ("Example\t/system/regular.ttc\t3\t80\t0\n"
               "Example\t/system/bold.ttc\t5\t200\t0\n"
               "Example\t/system/italic.ttf\t0\t80\t100\n"
               "Invalid\t/no.ttf\t-\t80\t0\n")
    monkeypatch.setattr(linux.subprocess, "check_output", lambda *args, **kwargs: records)
    monkeypatch.setattr(linux, "_faces", linux._faces.__wrapped__)
    assert linux.families() == ("Example",)
    assert linux.match("Example", False) == (Path("/system/regular.ttc"), 3)
    assert linux.match("Example", True) == (Path("/system/bold.ttc"), 5)
    assert linux.match("Missing", False) is None


def test_no_fontconfig_uses_pillow_fallback(monkeypatch):
    from csmodernmap import _fonts_linux as linux

    def missing(*args, **kwargs):
        raise FileNotFoundError

    monkeypatch.setattr(linux.subprocess, "check_output", missing)
    monkeypatch.setattr(linux, "_faces", linux._faces.__wrapped__)
    assert linux.default_family() == ""
    assert linux.families() == ()


def test_html_export_ignores_font_files(tmp_path):
    from types import SimpleNamespace
    from csmodernmap.web_export_v2 import payload_from_preview_bundle

    (tmp_path / "label-font-private.ttf").write_bytes(b"private")
    bundle = SimpleNamespace(root=tmp_path, manifest={"sources": {}, "layers": {}})
    payload = payload_from_preview_bundle(bundle)
    assert "fonts" not in payload["embedded"]
    assert "fonts" not in payload["manifest"]
