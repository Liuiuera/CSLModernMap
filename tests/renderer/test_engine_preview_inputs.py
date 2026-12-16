"""Request-local theme, preview and transit inputs on the shared engine boundary."""
from copy import deepcopy
from io import StringIO
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from csmodernmap import export_region, guir_backend, i18n, preview_scene
from csmodernmap.engine import preview_compile, preview_inputs
from csmodernmap.engine.transit import Transit
from csmodernmap.winui_engine import EngineServer, LoopScheduler


@pytest.fixture
def server(tmp_path):
    backend = guir_backend.GuirBackend(LoopScheduler(), settings_dir=tmp_path)
    engine = EngineServer(StringIO(), StringIO(), backend)
    backend.preview_enabled = True
    backend.document = SimpleNamespace(extensions={"map_tile_grid": {"source": "unavailable"}})
    backend.session = SimpleNamespace(document=backend.document)
    try:
        yield engine
    finally:
        backend.close()
        engine._preview_files.cleanup()


@pytest.mark.parametrize("is_map", [True, False])
def test_display_only_does_not_measure_city(server, is_map, monkeypatch):
    backend = server.backend
    options = backend._preview_source_options()
    expected = backend._preview_theme(backend._preview_style(), options, is_map)
    monkeypatch.setattr(export_region, "_object_bounds", lambda _: pytest.fail("unexpected geometry scan"))
    assert server.dispatch("getPreviewTheme", {"map": is_map}) == expected


@pytest.mark.parametrize("mode", ["initial", "changed", "unchanged", "force"])
def test_one_preparation_per_refresh(server, mode, monkeypatch):
    backend = server.backend
    expected = backend.preview_theme()
    if mode != "initial":
        _, options = preview_inputs.prepare(backend)
        signatures = options["sourceSignatures"]
        backend._preview_bundle_session = backend.session
        backend._preview_bundle = SimpleNamespace(
            retain=lambda: None,
            manifest={"sources": {}, "sourceSignatures": {} if mode == "changed" else signatures},
        )
    if mode == "unchanged":
        backend._preview_compile_signatures = {"obsolete": "old"}
    start = Mock()
    monkeypatch.setattr(preview_compile, "threading", SimpleNamespace(
        Thread=lambda **kw: SimpleNamespace(start=start), Lock=preview_compile.threading.Lock))
    calls = []
    for owner, key in ((guir_backend, "load_style"), (export_region, "_object_bounds"),
                       (preview_scene, "preview_source_signatures")):
        counter = Mock(wraps=getattr(owner, key))
        monkeypatch.setattr(owner, key, counter)
        calls.append(counter)
    result = server.dispatch("refreshPreview", {"force": mode == "force"})
    assert result == {"started": mode != "unchanged", "theme": expected}
    assert [counter.call_count for counter in calls] == [1, 1, 1]
    if mode == "unchanged":
        start.assert_not_called()
        assert backend._preview_compile_signatures is None
    else:
        start.assert_called_once()
        result["theme"]["baseText"].clear()
        assert backend._preview_build.style["labels"] == expected["baseText"]


def test_preview_fonts_follow_road_and_district_labels_only(server, tmp_path, monkeypatch):
    from csmodernmap import fonts

    for family in ("street", "district", "park"):
        (tmp_path / family).write_bytes(b"test")
    monkeypatch.setattr(fonts, "custom_font_path", lambda family, bold: tmp_path / family)
    style = server.backend._preview_style()
    labels = style["labels"]
    labels["road"]["font"] = "street"
    labels["district"]["font"] = "district"
    labels["park"]["font"] = "park"
    options = server.backend._preview_source_options()
    preview_scene.preview_source_signatures(style, options, prepare=True)
    assert set(options["fontInputs"]) == {"road", "district"}
    signature = options["sourceSignatures"]["labelFonts"]
    labels["park"]["font"] = "street"
    preview_scene.preview_source_signatures(style, options, prepare=True)
    assert options["sourceSignatures"]["labelFonts"] == signature
    labels["road"]["font"] = "park"
    preview_scene.preview_source_signatures(style, options, prepare=True)
    assert options["sourceSignatures"]["labelFonts"] != signature


def test_draft_style_does_not_change_transit_defaults_or_share_inputs(server):
    backend = server.backend
    draft = backend.current_style_data()
    draft["terrain"]["mode"] = "simple"
    draft["transports"]["width"] = 14
    expected = backend._preview_source_options(draft)
    prior = deepcopy(draft)
    preview_scene.preview_source_signatures(backend._preview_style(draft), expected, prepare=True)
    inputs = SimpleNamespace()
    inputs.style, inputs.options = preview_inputs.prepare(backend, draft)
    assert inputs.options == expected
    inputs.style["labels"].clear()
    assert draft == prior


def test_suspended_refresh_defers_new_scene_until_resume(server, monkeypatch):
    backend = server.backend
    backend.suspend_preview_compile()
    monkeypatch.setattr(export_region, "_object_bounds", lambda _: pytest.fail("unexpected geometry scan"))
    result = server.dispatch("refreshPreview", {"force": True})
    assert result["started"]
    assert backend._pending_preview[1:3] == (None, True)
    assert backend._preview_build is None


def test_transit_summary_keeps_rows_and_does_not_retain_an_old_document(server):
    backend = server.backend
    backend.document.transit_lines = [
        SimpleNamespace(id=i, kind=kind) for i, kind in
        [(2, "Bus"), (2, "Bus"), (3, "Metro"), (7, "Unknown")]
    ]
    groups = backend.transit_ids_by_type()
    assert Transit._summary(groups, {"types": ["Bus"], "line_ids": None}) == {
        "selected": 2, "total": 2, "types": ["Bus"]}
    assert Transit._summary(groups, {"types": ["Bus"], "line_ids": []}) == {
        "selected": 0, "total": 2, "types": []}
    assert Transit._summary(groups, {"types": ["Bus", "Metro"], "line_ids": [3]}) == {
        "selected": 1, "total": 3, "types": ["Metro"]}
    backend.document = None
    assert backend.transit_ids_by_type() == {}


def test_catalog_keys_are_language_independent(monkeypatch):
    keys = i18n.catalog_keys()
    assert keys == frozenset().union(*i18n._keys_by_lang.values())
    monkeypatch.setattr(i18n, "LANG", "en")
    assert i18n.catalog_keys() is keys


def test_builtin_defaults_reuse_only_unmodified_theme(server, monkeypatch):
    backend = server.backend
    original = backend.current_style_data()
    raw = deepcopy(original)
    with monkeypatch.context() as patch:
        patch.setattr(guir_backend, "load_style", lambda _: pytest.fail("reloaded built-in default"))
        defaults = server.themes._defaults(backend.theme_stem, raw)
    defaults["labels"].clear()
    assert raw == original
    raw["water"]["color"] = "#112233"
    backend.style_overrides[backend.theme_stem] = raw
    assert server.themes._defaults(backend.theme_stem, raw) == original


def test_line_selection_does_not_rebuild_geometry_catalog(server, monkeypatch):
    backend = server.backend
    backend.document.transit_lines = [SimpleNamespace(id=12, kind="Bus")]
    monkeypatch.setattr(backend, "transit_line_catalog", lambda: pytest.fail("geometry queried"))
    assert server.dispatch("setTransitLines", {"lineIds": [12, 12]}) == {"lineIds": [12]}
    with pytest.raises(ValueError, match="unknown transit line"):
        server.dispatch("setTransitLines", {"lineIds": [99]})
