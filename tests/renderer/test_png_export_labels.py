"""Exercise exported pixels and the GUI -> worker settings boundary."""
from copy import deepcopy
from types import SimpleNamespace
from unittest.mock import Mock, patch

import numpy as np
import pytest
from PIL import Image

from csmodernmap import guir_backend as backend_module
from csmodernmap.cmm import District, DisplayName, DocumentSession, Vec2
from csmodernmap.cmm import MapDocument
from csmodernmap.gui_render_worker import _build_normal_renderer, run_render_task
from csmodernmap.ui_contracts import ExportRequest, RenderRegion


def _all_poi_visible():
    return {
        "icons": {"transit": True, "facility": True, "ordinary": True, "area": True},
        "names": {"transit": True, "facility": True, "ordinary": True, "area": True},
    }


@pytest.fixture
def backend(tmp_path):
    return backend_module.GuirBackend(SimpleNamespace(
        call_soon=lambda *_: None, call_later=lambda *_: None, cancel=lambda *_: None),
        settings_dir=tmp_path)


def named_document(game):
    document = MapDocument.from_dict(dict(metadata={"origin": {"game": game}},
        networks=[dict(id=1, start_id=1, end_id=2, name="Road", kind="ROAD", level="BRANCH",
                       display_name="Named Road", geometry=[[-7000, 0, -4000], [7000, 0, -4000]])],
        buildings=[dict(id=2, name="Hospital", display_name=dict(text="Named Hospital", source="custom"),
                        category_id="BUILDING_TITLE[Hospital]" if game == "cs1" else "Assets.NAME[Hospital01]",
                        service="HealthCare", icls="HealthCare Facility",
                        footprint=[[-100, -100], [100, -100], [100, 100], [-100, 100]])]))
    document.districts = [
        District(3, DisplayName("Named District", "custom"), "DISTRICT", "ORDINARY",
                 [Vec2(-4000, 4000)], position=Vec2(-4000, 4000)),
        District(4, DisplayName("Named Park", "custom"), "PARK_ZONE", "PARK",
                 [Vec2(4000, 4000)], position=Vec2(4000, 4000), source_raw="Generic"),
    ]
    return document


@pytest.mark.parametrize("game,size,aa", [("cs1", 512, False), ("cs2", 1024, True)])
def test_png_contains_each_enabled_name_and_respects_switches(backend, tmp_path, game, size, aa):
    backend.source_file = "named.cmm"
    backend.layer_visibility = {"poi": True, "label": True}
    backend.road_names = backend.district_names = True
    colors = {"road": "#ef0102", "district": "#03ee04"}
    style = backend.current_style_data()
    for kind, color in colors.items():
        style["labels"][kind].update(size=16, color=color, stroke="#ffffff")
    # 功能区名称由 POI 控制，历史 labels.park 样式不应独立产生文字。
    style['labels']['park'].update(size=16, color='#0506ed', stroke='#ffffff')
    backend.style_overrides[backend.theme_stem] = style
    output_profile = backend.get_output_profile("normal_png")
    output_profile.update(size=size, aa=aa)
    job = backend.capture_png_export_job(
        "map", output_profile=output_profile)
    backend._attach_poi_render_config(
        job, "normal_png", visibility_snapshot=_all_poi_visible())
    # An old queued job / saved preference must no longer suppress text.
    job["detail_mode"] = "overview"
    session = DocumentSession(named_document(game))

    def render(payload):
        image = run_render_task(payload, session=session)["image"]
        path = tmp_path / f"{game}.png"
        image.save(path)
        return np.asarray(Image.open(path).convert("RGB"))

    pixels = render(job)
    assert pixels.shape[:2] == (size, size)

    def has_color(image, color):
        rgb = np.array(tuple(bytes.fromhex(color[1:])))
        # Supersampling blends thin glyphs even at their darkest pixels.
        return np.any(np.max(np.abs(image.astype(int) - rgb), axis=2) <= 16)

    for color in colors.values():
        assert has_color(pixels, color), color

    no_names = deepcopy(job)
    no_names["ui"]["poi_visibility_snapshot"]["names"] = {
        "transit": False, "facility": False, "ordinary": False, "area": False,
    }
    no_poi_names = render(no_names)
    assert np.any(pixels != no_poi_names), "POI names never reached the PNG"

    legacy_name_toggle = deepcopy(job)
    legacy_name_toggle["ui"]["poi_names"] = False
    legacy_name_toggle["ui"]["transport_names"] = False
    assert np.array_equal(pixels, render(legacy_name_toggle))

    for field, kind in (("road_names", "road"), ("district_names", "district")):
        disabled = deepcopy(job)
        disabled["ui"][field] = False
        assert not has_color(render(disabled), colors[kind])

    disabled = deepcopy(job)
    disabled['ui']['zone_names'] = False
    assert np.array_equal(pixels, render(disabled))
    assert not has_color(pixels, '#0506ed')

    disabled = deepcopy(job)
    disabled["layers"] = ["poi"]
    disabled["ui"]["text_enabled"] = False
    poi_only = deepcopy(job)
    poi_only["layers"] = ["poi"]
    assert np.array_equal(render(disabled), render(poi_only))


def test_label_master_switch_is_applied_when_capturing_poi_visibility(backend):
    backend.layer_visibility = {"poi": True, "label": False}
    backend.split_map_symbols = True
    backend.set_map_symbol_visibility({"poi": True, "poi_text": True})
    visibility = _all_poi_visible()
    hidden = backend.capture_png_export_job("map", poi_visibility_snapshot=visibility)
    backend.layer_visibility["label"] = True
    shown = backend.capture_png_export_job("map", poi_visibility_snapshot=visibility)
    assert "label" not in hidden["layers"] and "label" in shown["layers"]
    assert not any(hidden["ui"]["poi_visibility_snapshot"]["icons"].values())
    assert shown["ui"]["poi_visibility_snapshot"] == visibility == _all_poi_visible()
    assert "park_names" not in shown["ui"]


def test_interchange_names_and_label_layer_are_independent(backend, monkeypatch):
    from csmodernmap import interchanges
    from csmodernmap.gui_render_worker import run_interchanges_task

    backend.source_file = "named.cmm"
    backend.session = DocumentSession(named_document("cs1"))
    backend.district_names = True
    backend.set_poi_visibility_snapshot(_all_poi_visible())
    original = backend.poi_visibility_snapshot()
    monkeypatch.setattr(backend, "_submit_image_file_job", lambda job, target, callbacks: job)
    monkeypatch.setattr(interchanges, "detect_interchanges", lambda *args, **kwargs: [
        {"region": (-8640, -8640, 8640, 8640)}])

    def render(names, layers):
        request = {"tile_size": 512, "poi_names": names, "layers": layers}
        job = backend.render_interchanges(None, request=request, target="interchanges.png")
        visibility = job["ui"]["poi_visibility_snapshot"]
        assert visibility["icons"] == original["icons"]
        assert visibility["names"] == (original["names"] if names else dict.fromkeys(original["names"], False))
        return run_interchanges_task(job, session=backend.session, progress=None,
                                     check_cancel=lambda: None)["image"].tobytes()

    icons = render(False, ["road", "poi"])
    assert icons != render(True, ["road", "poi"])
    assert icons != render(False, ["road", "poi", "label"])
    assert icons != render(False, ["road"])
    assert backend.poi_visibility_snapshot() == original


def test_export_snapshot_is_independent_of_later_live_settings(backend, monkeypatch):
    backend.source_file = "before.cmm"
    backend.set_rotation(90)
    backend.layer_visibility = {"label": True, "poi": True, "road": True}
    backend.road_names = True
    backend.poi_hidden_categories = {"school"}
    backend.apply_style_override("terrain.mode", "shade")
    backend.apply_style_override("terrain.shade", 72)
    backend.apply_style_override("terrain.sun", 128)
    region = RenderRegion((100, 200, 1100, 1200), source="selection")
    profile = backend.get_poi_profile("normal_png")
    profile["groups"]["transit"]["distance_m"] = 222.0
    visibility = _all_poi_visible()
    output_profile = backend.get_output_profile("normal_png")
    output_profile.update(size=2048, rotation=90, aa=True)
    request = ExportRequest(region=region, render_snapshot=backend.capture_png_export_job(
                                "map", region, output_profile=output_profile,
                                poi_profile=profile,
                                poi_visibility_snapshot=visibility),
                            theme_snapshot={"name": backend.theme_stem,
                                            "data": backend.current_style_data()},
                            layer_snapshot=backend.layer_visibility)
    request = ExportRequest.from_dict(request.to_dict())
    backend.source_file = "after.cmm"
    backend.road_names = False
    backend.set_poi_profile("normal_png", {**profile, "merge_enabled": False})
    backend.layer_visibility.clear()
    backend.rotation = 0
    backend.apply_style_override("terrain.shade", 0)
    jobs = []
    monkeypatch.setattr(backend, "_submit_image_file_job", lambda job, *_: (jobs.append(job), True)[1])
    assert backend.render_png_export(request)
    job = jobs[0]
    assert job is request.render_snapshot
    assert job["file"] == "before.cmm"
    assert tuple(job["region"]) == region.bounds
    assert job["aa"] and job["ui"]["rotation"] == 90
    assert job["size"] == 2048 and "sel_size" not in job
    assert job["ui"]["road_names"]
    assert job["ui"].keys().isdisjoint({
        "text_enabled", "poi_names", "transport_names", "poi_player_names", "poi_important_names",
        "poi_building", "poi_transit", "poi_density", "merge_enabled", "merge_distance", "merge_overrides",
        "same_facility_merge", "facility_hierarchy_enabled", "building_merge_enabled", "transit_merge_enabled",
        "facility_child_min_zoom", "block_gap_m", "hub_core_m",
    })
    assert job["ui"]["poi_profile"]["target"] == "normal_png"
    assert job["ui"]["poi_profile"]["merge_enabled"] is True
    assert job["ui"]["poi_profile"]["groups"]["transit"]["distance_m"] == 222.0
    assert job["ui"]["poi_visibility_snapshot"] == visibility
    renderer = _build_normal_renderer(job["ui"], job["style"], job["layers"],
                                      job["size"], "normal")
    assert renderer.style.get("terrain.hillshade.intensity") == .72
    assert renderer.style.get("terrain.hillshade.azimuth") == 128
    assert renderer.style.get("poi_icons.hidden_categories") == ["school"]
    assert renderer.style.get("poi_icons.active_profile.target") == "normal_png"
    assert renderer.style.get("poi_icons.active_profile.groups.transit.distance_m") == 222.0
    assert renderer.style.get("poi_icons.visual_merge_enabled") is None
    assert renderer.style.get("poi_icons.visual_merge_distance") is None
    assert renderer.style.get("poi_icons.png_export") is None
    assert renderer.style.get("poi_icons.building.show_name") is True
    assert "detail_mode" not in backend._base_job(512)


def test_base_label_rules_and_local_collectors():
    from csmodernmap.cmm.model import RenderJob
    from csmodernmap import labeling

    assert labeling.RenderJob is RenderJob
    rules = labeling.load_rule_table()
    assert rules.views == ("normal", "transit")
    assert not rules.evaluate("ROAD_NAME", detail_level=1, policy_source="auto").allowed
    assert rules.evaluate("ROAD_NAME", detail_level=1, policy_source="manual").allowed
    for source in ("auto", "manual"):
        assert rules.evaluate("DISTRICT_NAME", detail_level=2, policy_source=source).allowed
        assert not rules.evaluate("PARK_NAME", policy_source=source).allowed
        for kind in ("ROAD_NAME", "DISTRICT_NAME"):
            assert not rules.evaluate(kind, view="transit", policy_source=source).allowed

    collect = Mock(return_value=[])
    pipeline = labeling.LabelPipeline(collectors={"ROAD_NAME": collect})
    data = MapDocument.from_dict({})
    assert pipeline.collect(data, {"use_game_names": True}) == []
    collect.assert_called_once_with(data, {"use_game_names": True})
    assert labeling.LabelPipeline().collectors["ROAD_NAME"] is labeling.collect_road_names


@pytest.mark.parametrize("kind", ["metro", "svg", "web_tile"])
def test_unsupported_render_job_modes(kind):
    from csmodernmap.layers.registry import default_layer_keys
    from csmodernmap.render_jobs import RenderJob, build_render_job
    from csmodernmap.services.poi import POIJobParams

    assert RenderJob.from_dict({"kind": kind}).validate() == (f"unknown render job kind: {kind}",)
    with pytest.raises(ValueError, match="unknown layer mode"):
        default_layer_keys(kind)
    with pytest.raises(ValueError, match="unknown render job kind"):
        build_render_job(kind)
    with pytest.raises(ValueError, match="unsupported POI scope"):
        POIJobParams(scope=kind)


def test_transit_renderers_build_only_their_own_phase(backend):
    from csmodernmap import gui_render_worker as worker

    ui = dict(backend._capture_ui_state(), elementScale=1.25)
    with patch.object(worker, "build_render_job", wraps=worker.build_render_job) as build:
        base = worker._build_normal_renderer(
            ui, backend.theme_stem, ["road"], (512, 1024), "transit").render_job
        overlay = worker._build_transit_renderer(
            ui, backend.theme_stem, {"types": ["Metro"], "stations": True}, (512, 1024)).render_job
    assert build.call_count == 2
    assert base.layers == ("road",)
    assert overlay.layers == ("transit", "poi")
    assert base.derive_params["phase"] == "base"
    assert not base.derive_params.get("transparent")
    assert overlay.derive_params["phase"] == "overlay"
    assert overlay.derive_params["transparent"] is True
    for job in (base, overlay):
        assert job.kind == "transit"
        assert job.detail_mode == "detailed"
        assert job.canvas == {"width": 512, "height": 1024, "zoom": .25}
        assert job.derive_params["elementScale"] == 1.25


def test_transit_view_options_reach_the_png_consumers(backend):
    from csmodernmap.gui_render_worker import _build_transit_renderer, _transit_base_layers
    options = {
        "layers": {"lines": False}, "stations": False, "line_label_enabled": False,
        "station_name_placement": "hidden", "facilities_enabled": False, "base_water": False,
        "base_road": False, "base_district": False,
        "line_width": 9, "station_diameter": 18, "merge_enabled": False,
        "merge_range": 87, "line_label_size": 21, "line_label_interval": 876,
        "facility_icon_size": 32,
    }
    ui = backend._capture_ui_state()
    backend._attach_poi_render_config(
        {"ui": ui}, "transit_png", visibility_snapshot=_all_poi_visible())
    renderer = _build_transit_renderer(ui, backend.theme_stem,
                                       {**options, "types": ["Metro"]}, 512)
    style = renderer.style
    assert style.get("transports.lines_visible") is False
    assert style.get("transports.width") == 9
    assert style.get("transports.station.enabled") is False
    assert style.get("transports.station.diameter") == 18
    assert style.get("transports.station.merge_enabled") is False
    assert style.get("transports.station.merge_range") == 87
    assert style.get("transports.label.enabled") is False
    assert style.get("transports.transit_view.label_size") == 21
    assert style.get("transports.label.repeat_interval") == 876
    assert style.get("poi_icons.enabled") is True
    assert style.get("poi_icons.transit.show_name") is True
    assert style.get("poi_icons.active_profile.target") == "transit_png"
    visibility = _all_poi_visible()
    for gate in ("icons", "names"):
        visibility[gate]["area"] = True
        visibility[gate]["transit"] = False
    assert style.get("poi_icons.visibility_snapshot") == visibility
    assert style.get("poi_icons.transit.icon_size") == 32
    assert _transit_base_layers(["road", "water", "district", "zone", "poi", "label", "metro", "building"],
                               options) == ["building"]

def test_png_submission_requires_a_captured_job(backend):
    with pytest.raises(ValueError, match="captured render job"):
        backend.render_png_export(ExportRequest())


@pytest.mark.parametrize("layers, owners", [(["poi"], [None]), (["metro", "poi"], [None, "building"])])
def test_only_a_separate_transit_overlay_takes_ownership_of_station_icons(backend, layers, owners):
    from csmodernmap.layers.poi_icon_layer import POIIconLayer

    renderer = _build_normal_renderer(backend._capture_ui_state(), backend.theme_stem, layers, 512, "normal")
    assert [layer.sublayer for layer in renderer._layers if isinstance(layer, POIIconLayer)] == owners
