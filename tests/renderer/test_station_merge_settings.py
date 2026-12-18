"""Station merge settings stay independent and reach preview and PNG models."""
from copy import deepcopy
import io
from types import SimpleNamespace

import pytest

from csmodernmap.cmm import MapDocument
from csmodernmap.gui_render_worker import _build_normal_renderer, _build_transit_renderer
from csmodernmap.guir_backend import GuirBackend
from csmodernmap.preview_scene import _preview_transit_params, preview_source_signatures
from csmodernmap.services.transit import build_transit_model
from csmodernmap.transit_context import build_transit_context
from csmodernmap.ui_contracts import ContextMode
from csmodernmap.winui_engine import EngineServer


def _poi_profiles(backend):
    return {target: backend.get_poi_profile(target)
            for target in ("preview", "transit_preview", "normal_png", "transit_png")}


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
    nodes = [dict(id=i, pos=[x, 0, 0]) for i, x in enumerate((0, 20, 400, 800), 1)]
    data = MapDocument.from_dict(dict(metadata={"origin": {"game": "cs1"}}, nodes=nodes,
        stops=[dict(id=i, network_node_id=i, kind=kind, position=n["pos"])
               for i, n in enumerate(nodes, 1)],
        transit_lines=[dict(id=11, name="A", kind=kind, user_color=[0, 0, 255, 255]),
                       dict(id=12, name="B", kind=kind, user_color=[0, 255, 255, 0])],
        routes=[dict(id=23, line_id=11, stop_ids=[1, 3]), dict(id=25, line_id=12, stop_ids=[2, 4])]))
    backend.document = data
    theme = backend.current_style_data()
    overrides = {kind.lower(): {"enabled": not enabled, "distance": 5}}
    theme["transports"].setdefault("station", {}).update(
        merge_enabled=False, merge_range=150, merge_overrides=overrides)
    backend.style_overrides[backend.theme_stem] = deepcopy(theme)
    old_metro = backend.transit_options(True)
    profiles = _poi_profiles(backend)
    for key, value in (("merge_enabled", enabled), ("merge_range", distance)):
        server.dispatch("setTransitOption", {"metro": False, "key": key, "value": value})

    options = backend._preview_source_options()
    assert options["station_merge_enabled"] is enabled
    assert options["station_merge_range"] == distance
    preview_source_signatures(backend._preview_style(), options, prepare=True)
    preview = build_transit_model(data, options["transitJob"])
    png_renderer = _build_transit_renderer(
        backend._capture_ui_state(), backend.theme_stem, {**server.transit_options(), "types": [kind]}, 1024)
    png, _ = build_transit_context(data, png_renderer.style.data["transports"], [kind])
    assert len(preview.stations) == len(png.stations) == count
    assert {tuple(s.member_stop_keys) for s in preview.stations} == {
        tuple(s.member_stop_keys) for s in png.stations}
    assert preview.job_params.station_merge.merge_range == distance
    assert backend.current_style_data() == theme
    assert backend.transit_options(True) == old_metro
    assert _poi_profiles(backend) == profiles


def test_map_station_toggle_matches_preview_and_export(engine):
    server, backend = engine
    backend.document = MapDocument.from_dict({})
    backend.set_layer_visibility("metro", True)

    def check(expected):
        model = server.dispatch("getTextIconSettings", {"target": "normal"})
        assert model["fields"]["transport.stations"] is expected
        state = server.snapshot()
        assert state["fields"]["transport.stations"] is state["mapTransitOptions"]["stations"] is expected
        html, _, _ = server._capture_output_snapshot(ContextMode.NORMAL, "HTML", {})
        assert html["view"]["options"]["stations"] is expected
        renderer = _build_normal_renderer(backend._capture_ui_state(), backend.theme_stem, ["metro"], 512, "normal")
        assert renderer.style.get("transports.station.enabled") is expected

    check(True)
    server.dispatch("setField", {"key": "transport.stations", "value": False})
    check(False)
    server.dispatch("setTransitOption", {"map": True, "key": "stations", "value": True})
    check(True)
    server.dispatch("setTextIconSettings", {"target": "normal", "theme": backend.theme_stem,
        "documentEpoch": 0, "fields": {"transport.stations": False}, "visibility": backend.poi_visibility_snapshot()})
    check(False)


def test_map_station_fields_use_views_and_preserve_poi_settings(engine, tmp_path):
    server, backend = engine
    server.dispatch("setPoiPolicy", {"documentEpoch": 0, "side": "preview", "view": "normal",
                                    "changes": {"groups.transit.merge_enabled": False,
                                                "groups.transit.distance_m": 180}})
    backend.document = MapDocument.from_dict({})
    profiles = _poi_profiles(backend)
    for field, option, default, value in (
        ("transport.merge", "merge_enabled", True, False),
        ("transport.distance", "merge_range", 48.0, 0),
    ):
        assert backend.map_transit_options()[option] == backend.field_value(field) == default
        assert server.dispatch("setField", {"key": field, "value": value}) == {"value": value}
        assert backend.map_transit_options()[option] == value
        assert backend.transit_options()[option] == backend.transit_options(True)[option] == default
    assert _poi_profiles(backend) == profiles

    reloaded = GuirBackend(backend.scheduler, settings_dir=tmp_path)
    try:
        renderer = _build_normal_renderer(
            reloaded._capture_ui_state(), reloaded.theme_stem, ["metro"], 512, "normal")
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
    assert {"merge_overrides", "merge_enabled", "merge_distance"}.isdisjoint(ui)
    ui["map_transport"] = {"types": ["Metro"], "line_ids": None, "stations": True}
    theme = ui["style_overrides"][backend.theme_stem]
    theme["transports"]["station"].update(
        merge_enabled=False, merge_range=90,
        merge_overrides={"metro": {"enabled": False, "distance": 90}})
    for renderer in (_build_normal_renderer(ui, backend.theme_stem, ["metro"], 512, "normal"),
                     _build_transit_renderer(ui, backend.theme_stem, ui["map_transport"], 512)):
        model, _ = build_transit_context(MapDocument.from_dict({}), renderer.style.data["transports"], ["Metro"])
        merge = model.job_params.station_merge
        assert (merge.merge_enabled, merge.merge_range, merge.overrides) == (True, 48.0, {})
    merge = _preview_transit_params(theme, {}).station_merge
    assert (merge.merge_enabled, merge.merge_range, merge.overrides) == (True, 48.0, {})


def test_partial_export_options_inherit_saved_station_settings(engine):
    _, backend = engine
    backend.update_transit_options(False, {"merge_enabled": False, "merge_range": 72.0})
    backend.document = MapDocument.from_dict({})
    job = backend.capture_png_export_job("transit", transit_options={"types": ["Metro"], "stations": True, "merge_range": 0})
    renderer = _build_transit_renderer(job["ui"], job["style"], job["opts"], 512)
    assert renderer.style.get("transports.station.merge_enabled") is False
    assert renderer.style.get("transports.station.merge_range") == 0
    assert backend.transit_options()["merge_range"] == 72.0


def test_merge_settings_invalidate_station_source_and_persist(engine, tmp_path):
    server, backend = engine
    backend.document = MapDocument.from_dict({})
    style = backend._preview_style()
    signatures = [preview_source_signatures(style, backend._preview_source_options())]
    for key, value in (("merge_range", 0), ("merge_enabled", False)):
        server.dispatch("setTransitOption", {"metro": False, "key": key, "value": value})
        signatures.append(preview_source_signatures(style, backend._preview_source_options()))
    for before, after in zip(signatures, signatures[1:]):
        assert before["stations"] != after["stations"]
        assert before["transit"] != after["transit"]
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
def test_merge_changes_preserve_other_view_and_poi_profiles(engine, metro):
    server, backend = engine
    other_view = backend.transit_options(not metro)
    profiles = _poi_profiles(backend)
    for key, value in (("merge_enabled", False), ("merge_range", 0)):
        result = server.dispatch("setTransitOption", {"metro": metro, "key": key, "value": value})
        assert result["options"][key] == value
    assert backend.transit_options(not metro) == other_view
    assert _poi_profiles(backend) == profiles


@pytest.mark.parametrize("ids", [None, [], [2, 1, 2]])
def test_preview_line_selection_is_shared_by_stations_and_transit_icons(engine, ids):
    _, backend = engine
    options = {"transit_types": ["plane", "Cable car"], "transit_line_ids": ids}
    preview_source_signatures(backend._preview_style(), options, prepare=True)
    params = options["transitJob"]
    icons = options["poiJobs"][1]
    assert params.enabled_line_ids == icons.transit_line_ids == (None if ids is None else tuple(dict.fromkeys(ids)))
    assert tuple(kind.registry_key for kind in params.enabled_types) == ("Airplane", "CableCar")
    assert tuple(kind.value for kind in params.enabled_types) == icons.transit_types


def test_all_and_empty_selection_have_distinct_cache_keys():
    from csmodernmap.cmm import JobParams

    assert JobParams().fingerprint != JobParams(enabled_types=()).fingerprint
