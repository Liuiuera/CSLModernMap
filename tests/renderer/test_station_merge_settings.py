"""Station merge settings stay independent and reach preview and PNG models."""
from copy import deepcopy
import io
from types import SimpleNamespace

import pytest

from cmm_test_factory import cs1_mapdata, document_from_mapdata
from csmodernmap.data import Node, Point, Transport, TransportStop
from csmodernmap.gui_render_worker import _build_normal_renderer, _build_transit_renderer
from csmodernmap.guir_backend import GuirBackend
from csmodernmap.preview_scene import _preview_transit_model, preview_source_signatures
from csmodernmap.transit_context import build_transit_context
from csmodernmap.winui_engine import EngineServer


@pytest.fixture
def engine(tmp_path):
    scheduler = SimpleNamespace(call_soon=lambda *_: None,
                                call_later=lambda *_: None, cancel=lambda *_: None)
    backend = GuirBackend(scheduler, settings_dir=tmp_path)
    server = EngineServer(io.StringIO(), io.StringIO(), backend)
    server.dispatch("refreshPreview", {"map": False})
    try:
        yield server, backend
    finally:
        backend.close()
        server._preview_files.cleanup()


@pytest.mark.parametrize("kind", ["Bus", "Metro"])
@pytest.mark.parametrize("enabled,distance,count", [
    (True, 0, 4), (True, 10, 4), (True, 48, 3), (True, 200, 3), (False, 48, 4),
])
def test_settings_reach_preview_and_png_station_groups(engine, kind, enabled, distance, count):
    server, backend = engine
    data = cs1_mapdata(
        nodes=[Node(i, Point(x, 0, 0), subsrv="PublicTransport" + kind)
               for i, x in enumerate((0, 20, 400, 800), 1)],
        transports=[
            Transport(11, "A", kind, (255, 0, 0, 255), [TransportStop(1), TransportStop(3)]),
            Transport(12, "B", kind, (0, 0, 255, 255), [TransportStop(2), TransportStop(4)]),
        ],
    )
    backend.document = document_from_mapdata(data)
    theme = backend.current_style_data()
    overrides = {kind.lower(): {"enabled": not enabled, "distance": 5}}
    backend.merge_overrides = deepcopy(overrides)
    theme["transports"].setdefault("station", {}).update(
        merge_enabled=False, merge_range=150, merge_overrides=deepcopy(overrides))
    backend.style_overrides[backend.theme_stem] = deepcopy(theme)
    old_metro = backend.transit_options(True)
    old_shared = backend.transit_merge_enabled, backend.hub_core_m
    for key, value in (("merge_enabled", enabled), ("merge_range", distance)):
        server.dispatch("setTransitOption", {"metro": False, "key": key, "value": value})

    options = backend._preview_source_options()
    assert options["station_merge_enabled"] is enabled
    assert options["station_merge_range"] == distance
    preview = _preview_transit_model(data, backend._preview_style(), options)
    png_renderer = _build_transit_renderer(
        backend._capture_ui_state(), backend.theme_stem, [kind], 1024,
        opts=server.transit_options())
    png, _, _ = build_transit_context(data, png_renderer.style.data["transports"], [kind])
    assert len(preview.stations) == len(png.stations) == count
    assert {tuple(s.member_stop_keys) for s in preview.stations} == {
        tuple(s.member_stop_keys) for s in png.stations}
    assert preview.job_params.station_merge.merge_range == distance
    assert backend.current_style_data() == theme
    assert backend.merge_overrides == overrides
    assert backend.transit_options(True) == old_metro
    assert (backend.transit_merge_enabled, backend.hub_core_m) == old_shared


def test_map_station_fields_use_views_and_preserve_poi_settings(engine, tmp_path):
    server, backend = engine
    backend.merge_enabled, backend.merge_distance = False, 190
    backend.set_merge_override("metro", enabled=False, distance=180)
    backend.document = document_from_mapdata(cs1_mapdata())
    old_shared = backend.transit_merge_enabled, backend.hub_core_m
    for field, option, default, value in (
        ("transport.merge", "merge_enabled", True, False),
        ("transport.distance", "merge_range", 48.0, 0),
    ):
        assert backend.map_transit_options()[option] == backend.field_value(field) == default
        assert server.dispatch("setField", {"key": field, "value": value}) == {"value": value}
        assert backend.map_transit_options()[option] == value
        assert backend.transit_options()[option] == backend.transit_options(True)[option] == default
    assert (backend.transit_merge_enabled, backend.hub_core_m) == old_shared
    assert backend.merge_overrides["metro"] == {"enabled": False, "distance": 180}
    assert (backend.merge_enabled, backend.merge_distance) == (False, 190)

    reloaded = GuirBackend(backend.scheduler, settings_dir=tmp_path)
    try:
        renderer = _build_normal_renderer(
            reloaded._capture_ui_state(), reloaded.theme_stem, ["metro"], 512, False, "normal")
        assert renderer.style.get("transports.station.merge_enabled") is False
        assert renderer.style.get("transports.station.merge_range") == 0
        reloaded.document = backend.document
        preview = reloaded._preview_source_options(transit_options=reloaded.map_transit_options())
        assert preview["station_merge_enabled"] is False
        assert preview["station_merge_range"] == 0
    finally:
        reloaded.close()


def test_workers_and_preview_default_without_view_or_legacy_options(engine):
    _, backend = engine
    ui = backend._capture_ui_state()
    for key in ("map_transport", "merge_overrides", "merge_enabled", "merge_distance"):
        del ui[key]
    theme = ui["style_overrides"][backend.theme_stem]
    theme["transports"]["station"].update(
        merge_enabled=False, merge_range=90,
        merge_overrides={"metro": {"enabled": False, "distance": 90}})
    for renderer in (_build_normal_renderer(ui, backend.theme_stem, ["metro"], 512, False, "normal"),
                     _build_transit_renderer(ui, backend.theme_stem, ["Metro"], 512)):
        model, _, _ = build_transit_context(cs1_mapdata(), renderer.style.data["transports"], ["Metro"])
        merge = model.job_params.station_merge
        assert (merge.merge_enabled, merge.merge_range, merge.overrides) == (True, 48.0, {})
    merge = _preview_transit_model(cs1_mapdata(), theme, {}).job_params.station_merge
    assert (merge.merge_enabled, merge.merge_range, merge.overrides) == (True, 48.0, {})


def test_partial_export_options_inherit_saved_station_settings(engine):
    _, backend = engine
    backend.update_transit_options(False, {"merge_enabled": False, "merge_range": 72.0})
    job = backend._build_transit_job(opts={"types": ["Metro"], "stations": True, "merge_range": 0})
    renderer = _build_transit_renderer(job["ui"], job["style"], job["types"], 512, opts=job["opts"])
    assert renderer.style.get("transports.station.merge_enabled") is False
    assert renderer.style.get("transports.station.merge_range") == 0
    assert backend.transit_options()["merge_range"] == 72.0


def test_merge_settings_invalidate_station_source_and_persist(engine, tmp_path):
    server, backend = engine
    backend.document = document_from_mapdata(cs1_mapdata())
    style = backend._preview_style()
    signatures = [preview_source_signatures(style, backend._preview_source_options())]
    for key, value in (("merge_range", 0), ("merge_enabled", False)):
        server.dispatch("setTransitOption", {"metro": False, "key": key, "value": value})
        signatures.append(preview_source_signatures(style, backend._preview_source_options()))
    for before, after in zip(signatures, signatures[1:]):
        assert before["stations"] != after["stations"]
        assert before["roads"] == after["roads"]

    reloaded = GuirBackend(backend.scheduler, settings_dir=tmp_path)
    try:
        # A type-only session selection must retain the saved merge settings.
        reloaded.set_transit_type_enabled("Bus", False)
        assert reloaded.map_transit_options()["merge_enabled"] is True
        reloaded._preview_map_transport = False
        options = reloaded._preview_source_options()
        assert options["station_merge_enabled"] is False
        assert options["station_merge_range"] == 0
    finally:
        reloaded.close()


@pytest.mark.parametrize("metro", [False, True])
def test_merge_changes_preserve_other_view_and_category_overrides(engine, metro):
    server, backend = engine
    backend.merge_overrides = {"metro": {"enabled": True, "distance": 80}}
    overrides = deepcopy(backend.merge_overrides)
    other_view = backend.transit_options(not metro)
    shared = backend.transit_merge_enabled, backend.hub_core_m
    for key, value in (("merge_enabled", False), ("merge_range", 0)):
        result = server.dispatch("setTransitOption", {"metro": metro, "key": key, "value": value})
        assert result["options"][key] == value
    assert backend.merge_overrides == overrides
    assert backend.transit_options(not metro) == other_view
    assert (backend.transit_merge_enabled, backend.hub_core_m) == shared
