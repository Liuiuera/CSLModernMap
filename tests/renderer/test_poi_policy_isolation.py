"""Exercise the same scene and raster job boundaries used by WinUI."""
import json
from copy import deepcopy

import pytest

from csmodernmap.preview_scene import PreviewSceneCompiler, preview_source_signatures
from csmodernmap.gui_render_worker import run_render_task
from csmodernmap.services.poi import POIJobParams
from csmodernmap.ui_contracts import ContextMode
from test_city_artwork import city_job
from test_preview_export_sizing import transit_document


def patch(engine, side, view, **changes):
    return engine.dispatch("setPoiPolicy", {"documentEpoch": 0, "side": side, "view": view, "changes": changes})["profile"]


def test_station_icons_reach_both_preview_sources(city_job):
    from csmodernmap.cmm import DocumentSession
    from csmodernmap.services.poi.direct_mapping import load_mapping

    backend = city_job[0].backend
    backend.document = transit_document()
    backend.session = DocumentSession(backend.document)
    bundle = PreviewSceneCompiler.compile_full(backend.session, backend._preview_style(), 1,
                                               options=backend._preview_source_options())
    try:
        for source in ("pois", "transitViewPois"):
            features = json.loads((bundle.root / f"{source}.geojson").read_bytes())["features"]
            stops = [f["properties"] for f in features if f["properties"]["sourceKind"] == "stop"]
            assert len(stops) == len(backend.document.stops)
            for stop in stops:
                assert stop["iconStatus"] == "visible"
                assert stop["iconImage"] == load_mapping()["cs1::stop:metro"]["icons"]["cn_icons"]
                assert stop["visibleZooms"]
    finally:
        bundle.close()


@pytest.mark.parametrize("split", [False, True])
def test_transit_reset_only_changes_editable_visibility(city_job, split):
    engine = city_job[0]
    backend = engine.backend
    backend.split_map_symbols = split
    defaults = engine.dispatch("getTextIconSettings", {"target": "normal"})["visibilityDefaults"]
    previous = {channel: {group: not value for group, value in groups.items()}
                for channel, groups in defaults.items()}
    backend.set_poi_visibility_snapshot(previous)
    model = engine.dispatch("getTextIconSettings", {"target": "transit"})
    for channel, groups in model["visibilityDefaults"].items():
        for group, value in groups.items():
            expected = defaults if group in ("facility", "ordinary") else previous
            assert value is expected[channel][group]
    # Older clients send every default, including controls absent from the transit dialog.
    engine.dispatch("setTextIconSettings", {"target": "transit", "documentEpoch": 0,
        "theme": model["theme"], "fields": {}, "visibility": defaults,
        "options": model["optionDefaults"]})
    assert backend.poi_visibility_snapshot() == model["visibilityDefaults"]


def test_preview_and_raster_outputs_are_independent(city_job):
    engine, _, _, session = city_job
    backend = engine.backend
    backend.set_layer_visibility("poi", True)
    backend.set_layer_visibility("label", True)
    options = backend._preview_source_options()

    def preview_points():
        bundle = PreviewSceneCompiler.compile_full(session, backend._preview_style(), 1, options=dict(options))
        try:
            features = json.loads((bundle.root / "pois.geojson").read_text(encoding="utf-8"))["features"]
            assert features
            return [(item["properties"]["poiId"], item["properties"]["visibleZooms"]) for item in features]
        finally:
            bundle.close()

    def png_job():
        job, _, _ = engine._capture_output_snapshot(ContextMode.NORMAL, "PNG", {"output": {"size": 512}})
        job["layers"] = ["poi", "label"]
        return job

    def pixels(job):
        image = run_render_task(job, session=session)["image"].convert("RGB")
        assert image.size == (512, 512) and any(low != high for low, high in image.getextrema())
        return image.tobytes()

    points = preview_points()
    style = backend._preview_style()
    signatures = preview_source_signatures(style, options)
    patch(engine, "png", "normal", density_enabled=False, png_internal_buildings=True)
    assert preview_source_signatures(backend._preview_style(), options) == signatures
    assert preview_points() == points
    original = png_job()
    before = pixels(deepcopy(original))
    patch(engine, "preview", "normal", overlap_avoidance=False)
    assert preview_source_signatures(backend._preview_style(), options) == signatures
    assert not backend.preview_theme()["poi"]["overlapAvoidance"]
    patch(engine, "preview", "normal", density_enabled=False, **{"groups.ordinary.distance_m": 200})
    assert preview_source_signatures(backend._preview_style(), options)["pois"] != signatures["pois"]
    assert original["ui"]["poi_profile"] == png_job()["ui"]["poi_profile"]
    assert pixels(png_job()) == before


def test_catalog_depends_on_entity_rules_and_not_layout(city_job):
    engine = city_job[0]
    backend = engine.backend
    options = backend._preview_source_options()
    original = backend._preview_style()
    key = POIJobParams.from_style(original).fingerprint
    original_sources = preview_source_signatures(original, options)
    patch(engine, "preview", "normal", density_tier="dense", overlap_avoidance=False)
    style = backend._preview_style()
    assert POIJobParams.from_style(style).fingerprint == key
    signatures = preview_source_signatures(style, options)
    assert signatures["pois"] != original_sources["pois"]
    assert signatures["transitViewPois"] == original_sources["transitViewPois"]
    patch(engine, "preview", "normal", **{"groups.transit.distance_m": 300})
    style = backend._preview_style()
    assert POIJobParams.from_style(style).fingerprint != key
    assert preview_source_signatures(style, options)["transitViewPois"] == original_sources["transitViewPois"]


@pytest.mark.parametrize("context", ["normal", "selection", "random_spot", "transit"])
def test_png_quick_png_and_html_choose_their_own_frozen_view(city_job, context):
    engine = city_job[0]
    view = "transit" if context == "transit" else "normal"
    preview = patch(engine, "preview", view, density_tier="sparse")
    png = patch(engine, "png", view, density_tier="dense")
    for fmt, quick, expected in (("PNG", True, png), ("PNG", False, png), ("HTML", False, preview)):
        job, _, _ = engine._capture_output_snapshot(ContextMode(context), fmt, {"quickPng": quick})
        if fmt == "HTML":
            assert job["preview_profiles"][view] == expected
            assert job["view"]["mode"] == ("transit" if view == "transit" else "map")
            patch(engine, "preview", view, density_enabled=False)
            style = engine.backend._preview_style(profiles=job["preview_profiles"])
            cfg = style["poi_icons"]["transit_profile" if view == "transit" else "active_profile"]
            assert cfg["density_enabled"] and cfg["density_tier"] == "sparse"
        else:
            assert job["poi_profile"] == expected
            assert job["ui"]["poi_profile"]["view"] == view


def test_png_distance_filter_runs_before_independent_pixel_density(city_job):
    from PIL import Image, ImageDraw
    from csmodernmap.gui_render_worker import _load_ui_style
    from csmodernmap.layers.base import RenderContext
    from csmodernmap.layers.poi_icon_layer import BuildingPOILayer
    from test_poi_png_distance_filter import _item
    engine = city_job[0]
    items = [_item("hospital-a", "hospital", 2), _item("hospital-b", "hospital", 22)]
    layer = BuildingPOILayer()
    def selected():
        job, _, _ = engine._capture_output_snapshot(ContextMode.NORMAL, "PNG", {})
        style = _load_ui_style(job["ui"], job["style"])
        image = Image.new("RGBA", (100, 100))
        layer.ctx = RenderContext(image, ImageDraw.Draw(image), lambda x, z: (x, z), style, zoom=1, final_zoom=1)
        return [p.poi_id for p in layer._visual_cluster(items, style.get("poi_icons", {}))]
    patch(engine, "png", "normal", density_enabled=False)
    assert selected() == ["hospital-a", "hospital-b"]
    patch(engine, "png", "normal", **{"distance_filters.ordinary.distance_filter_enabled": True,
                                      "distance_filters.ordinary.distance_m": 30})
    assert selected() == ["hospital-a"]


@pytest.mark.parametrize("split", [False, True])
def test_text_icon_edits_are_scoped_to_view_and_host(city_job, split):
    engine = city_job[0]
    engine.backend.split_map_symbols = split

    def read(target):
        return engine.dispatch("getTextIconSettings", {"target": target})

    normal = read("normal")
    transit = read("transit")
    metro = engine.dispatch("getSnapshot", {})["metroOptions"]

    def save(target, **changes):
        engine.dispatch("setTextIconSettings", {"target": target, "documentEpoch": 0,
            "theme": normal["theme"], "visibility": normal["visibility"], "fields": {}, **changes})

    for target in ("metro", "preview", "normal_png", "transit_png", "random_spot"):
        with pytest.raises(ValueError):
            read(target)
        with pytest.raises(ValueError):
            save(target)
    road = not normal["fields"]["label.roads"]
    stations = not transit["options"]["stations"]
    with pytest.raises(ValueError):
        save("transit", fields={"label.roads": road}, options={"stations": stations})
    with pytest.raises(ValueError):
        save("normal", fields={"label.roads": road}, options={"stations": stations})
    with pytest.raises(ValueError):
        save("transit", options={"merge_enabled": True})
    with pytest.raises(ValueError):
        save("transit", enabled=False)
    with pytest.raises(ValueError):
        save("transit", mapSymbolVisibility={"poi": False})
    with pytest.raises(ValueError):
        if split:
            save("normal", enabled=False)
        else:
            save("normal", profile=engine.backend.get_poi_profile("preview"))
    assert read("normal") == normal and read("transit") == transit

    switch = {"mapSymbolVisibility": {"poi": False}} if split else {"enabled": False}
    save("normal", fields={"label.roads": road}, **switch)
    options = {"stations": stations, "facilities_enabled": False,
               "station_name_placement": "hidden", "station_name_size": 14}
    save("transit", options=options)
    updated = read("normal")
    assert updated["fields"]["label.roads"] is road
    assert (updated["mapSymbolVisibility"]["poi"] if split else updated["enabled"]) is False
    assert read("transit")["options"] == options
    assert engine.dispatch("getSnapshot", {})["metroOptions"] == metro
    engine.dispatch("setTransitOption", {"documentEpoch": 0, "metro": True,
                    "key": "merge_enabled", "value": not metro["merge_enabled"]})
    assert engine.dispatch("getSnapshot", {})["metroOptions"]["merge_enabled"] != metro["merge_enabled"]


def test_macos_text_editor_writes_preview_policy(city_job):
    engine = city_job[0]
    engine.backend.split_map_symbols = True
    png = patch(engine, "png", "normal", density_tier="dense")
    response = engine.dispatch("getTextIconSettings", {"target": "normal"})
    response["profile"]["density_tier"] = "sparse"
    engine.dispatch("setTextIconSettings", {"theme": response["theme"], "target": "normal",
        "documentEpoch": 0, "fields": {}, "visibility": response["visibility"], "profile": response["profile"]})
    assert engine.backend.get_poi_profile("preview")["density_tier"] == "sparse"
    assert engine.backend.get_poi_profile("normal_png") == png


def test_macos_draft_density_updates_only_the_draft(city_job):
    engine = city_job[0]
    engine.backend.split_map_symbols = True
    png = patch(engine, "png", "normal", density_tier="dense")
    density = {"density_enabled": False, "density_tier": "sparse"}
    config, rotation, job, layout = engine._city_draft_job({"longEdge": 512, "poiDensity": density})
    engine._city_draft = {"params": config, "rotation": rotation, "job": job,
                          "layout": layout, "waiting": True, "revision": 1}
    assert job["poi_profile"] == {**png, **density}
    assert engine._city_draft_state()["config"]["poiDensity"] == density
    assert engine.backend.get_poi_profile("normal_png") == png


@pytest.mark.parametrize("broken", [False, {"groups": {"transit": {"distance_m": "broken"}}}])
def test_broken_transit_png_policy_does_not_block_preview_or_raster(city_job, broken):
    engine, _, _, session = city_job
    backend = engine.backend
    backend._settings["values"]["poi_profiles"]["png"]["transit"] = broken
    backend._load_poi_settings()
    bundle = PreviewSceneCompiler.compile_full(session, backend._preview_style(), 1,
        options=backend._preview_source_options())
    try:
        assert bundle.manifest["sources"]
    finally:
        bundle.close()
    job, _, _ = engine._capture_output_snapshot(ContextMode.NORMAL, "PNG", {"output": {"size": 512}})
    image = run_render_task(job, session=session)["image"].convert("RGB")
    assert image.size == (512, 512) and any(low != high for low, high in image.getextrema())
    assert backend.get_poi_profile("transit_png")["groups"]["transit"]["distance_m"] == 80
    warnings = engine._render_warnings()
    assert any("poi_profiles.png.transit" in warning for warning in warnings)
    assert len(backend.poi_profile_warnings()) == 1
    assert backend._collect_settings_values()["poi_profiles_recovery"]


def test_future_policy_uses_session_defaults_without_overwriting_newer_settings(city_job):
    from csmodernmap.poi_profiles import default_poi_profile, PROFILE_SCHEMA_VERSION
    engine = city_job[0]
    backend = engine.backend
    future = {"schema_version": PROFILE_SCHEMA_VERSION + 1, "futureData": {"preserve": [1, 2]}}
    backend._settings["values"]["poi_profiles"] = deepcopy(future)
    backend._load_poi_settings()

    assert backend.get_poi_profile("preview") == default_poi_profile("preview")
    assert backend._preview_style()
    assert engine._capture_output_snapshot(ContextMode.NORMAL, "PNG", {})[0]
    changed = backend.get_poi_profile("normal_png")
    changed["density_tier"] = "dense"
    backend.set_poi_profile("normal_png", changed)
    assert backend.get_poi_profile("normal_png")["density_tier"] == "dense"
    assert backend._settings["values"]["poi_profiles"] == future
    assert backend._collect_settings_values()["poi_profiles"] == future
    assert len(backend.poi_profile_warnings()) == 1


def test_restoring_published_poi_mapping_retires_pending_preview(city_job, tmp_path):
    from types import SimpleNamespace
    from unittest.mock import Mock
    from csmodernmap.engine import preview_inputs
    from csmodernmap.services.poi.direct_mapping import save_mapping

    backend = city_job[0].backend
    backend.preview_enabled = True
    backend.poi_mapping_override = path = tmp_path / "map.json"
    backend._callbacks = {}
    published = preview_inputs.prepare(backend)[1]["sourceSignatures"]
    backend._preview_bundle = SimpleNamespace(manifest={"sources": {}, "sourceSignatures": published})
    backend._preview_bundle_session = backend.session
    save_mapping({"cs1::test": {"game": "cs1", "id": "test", "display": True,
                                "icons": {"cn_icons": ""}}}, path)
    pending = preview_inputs.prepare(backend)[1]["sourceSignatures"]
    assert pending["pois"] != published["pois"]
    backend._preview_compile_signatures = pending
    backend._preview_build = task = Mock()
    revision = backend._preview_revision

    path.unlink()
    backend.poi_mapping_saved()

    task.retire.assert_called_once()
    assert backend._preview_revision > revision
    assert backend._preview_build is backend._preview_compile_signatures is None
