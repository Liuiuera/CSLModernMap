"""Dark map presets stay independent of UI appearance and personal theme copies."""
from pathlib import Path
import subprocess
import sys

import pytest
import yaml
from PIL import Image, ImageColor

from csmodernmap import gui_render_worker, i18n
from csmodernmap.cli.themes import load_theme
from csmodernmap.engine.theme_catalog import PRESET_LABELS, _theme_stem_for
from csmodernmap.engine.themes import parse_theme_file, validate_theme_draft
from csmodernmap.poi_color import mix_color, poi_tint_base
from csmodernmap.preview_theme import preview_theme
from csmodernmap.style import Style
from test_theme_library_v31 import backend_at

PAIRED = ("modern", "urban_white", "bright", "warm_natural", "vintage")


@pytest.fixture(scope="module")
def theme_previews(tmp_path_factory):
    output = tmp_path_factory.mktemp("theme-previews")
    generator = Path(__file__).parents[2] / "tools/renderer/generate_winui_theme_previews.py"
    subprocess.run([sys.executable, "-B", str(generator), "--output", str(output)], check=True)
    icons = {path.stem: path.read_bytes() for path in output.glob("*.pdf")}
    assert icons.keys() == PRESET_LABELS.keys() - {"satellite"}
    assert len(set(icons.values())) == len(icons)
    return output


@pytest.mark.parametrize("day", PAIRED)
def test_dark_presets_in_the_gallery_and_editable_exports(day, theme_previews):
    identity = day + "_dark"
    ids = list(PRESET_LABELS)
    assert ids[ids.index(day) + 1] == identity
    for language in i18n.AVAILABLE_LANGS:
        name = i18n.tr_for(language, PRESET_LABELS[identity])
        assert name != PRESET_LABELS[identity]
        assert _theme_stem_for(name) == identity
    for stem in (day, identity):
        icon = (theme_previews / f"{stem}.pdf").read_bytes()
        assert icon.startswith(b"%PDF-") and b"/MediaBox [0 0 76 38]" in icon

    data = load_theme(identity)
    assert parse_theme_file(yaml.safe_dump(data).encode()) == data
    assert data["poi_icons"]["appearance"] == "dark"
    assert not data["poi_icons"]["bg_circle"]
    assert data["poi_icons"]["bg_circle_size"] == data["poi_icons"]["icon_size"] + 2
    theme = preview_theme(data)
    assert theme["terrain"]["darkOverlays"]
    assert theme["building"]["poiTintBase"] == data["buildings"]["default"]
    assert theme["traffic"]["noDataColor"] == data["traffic"]["no_data_color"]
    assert theme["road"]["background"] != preview_theme(load_theme(day))["road"]["background"]
    assert theme["label"]["strokes"]["poi"]["color"] == data["poi_icons"]["name_stroke"]


def test_bright_is_the_modern_variant_with_separate_bridge_and_tunnel_styles():
    modern, bright = map(load_theme, ("modern_dark", "bright_dark"))
    for key in ("canvas", "water", "built_area", "forest", "buildings"):
        assert bright[key] == modern[key]
    assert bright["terrain"]["elevation_colors"] == modern["terrain"]["elevation_colors"]
    for level in ("main", "branch", "highway"):
        a, b = [ImageColor.getcolor(d["roads"][level]["fill"], "L")
                for d in (modern, bright)]
        assert b > a
        assert len({bright["roads"][level + suffix]["fill"] for suffix in ("", "_elevated", "_tunnel")}) == 3


def test_selected_dark_theme_and_personal_copy_survive_restart(tmp_path):
    with backend_at(tmp_path) as backend:
        assert backend.set_theme("modern_dark")
        backend.save_settings_now()
    with backend_at(tmp_path) as backend:
        assert backend.theme_stem == "modern_dark"
        edited = backend.current_style_data()
        edited["poi_icons"]["appearance"] = "light"
        backend.commit_current_theme(edited)
        identity = backend.theme_stem
        assert identity in backend.user_themes
        backend.save_settings_now()
    with backend_at(tmp_path) as backend:
        assert backend.theme_stem == identity
        assert backend.current_style_data()["poi_icons"]["appearance"] == "light"
        assert backend.current_style_data()["canvas"]["dark_overlays"]
        assert backend.theme_data("modern_dark")["poi_icons"]["appearance"] == "dark"
        assert backend.theme_preset_origin(identity) == "modern_dark"


@pytest.mark.parametrize("identity", ["modern", "dark", "modern_dark"])
def test_transit_mask_and_poi_tint_keep_legacy_behavior(monkeypatch, identity):
    from types import SimpleNamespace

    data = load_theme(identity)
    renderer = SimpleNamespace(style=Style(data), render=lambda *a, **kw: Image.new("RGB", (2, 2), "red"))
    monkeypatch.setattr(gui_render_worker, "_build_normal_renderer", lambda *a, **kw: renderer)
    job = {"ui": {}, "style": identity, "opts": {"transit_mask": 1}, "layers": []}
    image, _ = gui_render_worker._render_transit_base(job, None, None, 2, None)
    dark = identity == "modern_dark"
    target = data["canvas"]["background"] if dark else "#FFFFFF"
    assert image.getpixel((0, 0)) == ImageColor.getrgb(target)
    base = data["buildings"]["default"] if dark else "#FFFFFF"
    assert poi_tint_base(data) == base
    assert mix_color((18, 27, 40), 1, ImageColor.getrgb(base)) == ImageColor.getrgb(base)
    job["opts"]["transit_mask"] = 0
    assert gui_render_worker._render_transit_base(job, None, None, 2, None)[0].getpixel((0, 0)) == (255, 0, 0)


def test_dark_theme_rejects_invalid_style_values():
    data = load_theme("modern_dark")
    data["poi_icons"]["appearance"] = "invalid"
    with pytest.raises(ValueError, match="poi_icons.appearance"):
        validate_theme_draft(data)
