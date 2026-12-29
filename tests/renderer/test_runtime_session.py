"""Document results cross task boundaries only when their inputs agree."""
import json
from dataclasses import replace
from pathlib import Path

import pytest

from cs2_native_transit_fixture import native_document
from csmodernmap.cmm import DocumentSession, JobParams
from csmodernmap.services.poi import POIJobParams
from csmodernmap.services.poi.direct_mapping import bundled_path
from csmodernmap.services.station import StationSidecarError


def test_session_snapshot_owns_its_entries_but_not_another_map_or_task(tmp_path):
    source = DocumentSession(native_document())
    early = source.for_background_render()
    model = source.transit_model()
    facilities = source.facility_catalog()
    navigation = source.navigation()
    params = POIJobParams()
    mapping = tmp_path / "mapping.json"
    mapping.write_bytes(bundled_path().read_bytes())
    pois = source.poi_catalog(params, override_path=mapping)
    source.service_cache.put("transit.artwork.base", {}, object())
    child = source.for_background_render()
    assert child.service_cache.get("transit.artwork.base", {}) is None
    assert child.transit_model() is model
    assert child.transit_model(JobParams(enabled_line_ids=())).lines == ()
    assert child.facility_catalog() is facilities
    assert child.facility_catalog().composites is facilities.composites
    assert child.navigation() is navigation
    assert child.poi_catalog(params, override_path=bundled_path()) is pois
    assert child.poi_catalog(replace(params, transit_line_ids=()), override_path=mapping) is not pois
    assert early.poi_catalog(params, override_path=mapping) is not pois
    assert early.navigation() is not navigation
    assert DocumentSession(native_document()).transit_model() is not model
    child.release()
    assert source.navigation() is navigation
    assert source.poi_catalog(params, override_path=mapping) is pois
    later = source.for_background_render()
    source.release()
    assert later.transit_model() is model
    assert source.transit_model() is not model


def test_background_observes_changed_and_removed_station_edits(tmp_path, modern_style):
    source = DocumentSession(native_document())
    path = tmp_path / 'city.cmm'
    source.document.metadata.source_path = str(path)
    model, pois = source.transit_model(), source.poi_catalog()
    sidecar = Path(str(path) + '.stations.json')
    edits = dict(schema_version='station-fix/v1', scope='stop-anchored', source_map=str(path),
                 edits=[dict(id='rename', kind='rename_stop', stop_key=model.stops[0].stop_key,
                             name='修订站名')])
    sidecar.write_text(json.dumps(edits), encoding='utf8')
    from csmodernmap.preview_scene import preview_source_signatures
    original = preview_source_signatures(modern_style, {})
    options = {"sourceMap": path}
    signed = preview_source_signatures(modern_style, options, prepare=True)
    assert {k for k in original if signed[k] != original[k]} == {
        "transit", "stations", "pois", "transitViewPois"}
    child = source.for_background_render()
    changed = child.transit_model()
    assert changed is not model and changed.station_fix_applied
    assert any(station.name.text == '修订站名' for station in changed.stations)
    assert child.poi_catalog() is not pois
    sidecar.write_text('{', encoding='utf8')
    with pytest.raises(StationSidecarError):
        child.poi_catalog()
    sidecar.unlink()
    assert child.poi_catalog() is pois
    assert child.transit_model() is model
    assert child.transit_model(station_fix=options["stationFix"]) is changed
    assert preview_source_signatures(modern_style, {"sourceMap": path}) == original


def test_route_and_topology_reuse_across_selection_preview_and_background(monkeypatch):
    from unittest.mock import Mock
    from csmodernmap.engine.transit_data import build_line_catalog
    from csmodernmap.preview_scene import _transit_features
    from csmodernmap.services.transit import geometry, model
    from csmodernmap.transit_context import build_transit_context

    document = native_document(((101, 102), (105, 106)))
    session = DocumentSession(document)
    resolve = Mock(wraps=geometry.resolve_route_geometry)
    normalize = Mock(wraps=model.normalize_transit)
    monkeypatch.setattr(geometry, "resolve_route_geometry", resolve)
    monkeypatch.setattr(model, "normalize_transit", normalize)
    row, = build_line_catalog(session)
    view, paths = build_transit_context(document, {}, ["Metro"], session=session)
    feature, = _transit_features(session, view, {"style": {}})
    assert len(paths[row["id"]].parts) == 2
    assert feature["properties"]["lengthMeters"] == row["length_m"]
    other = session.for_background_render()
    assert not other.transit_model(JobParams(enabled_types=())).lines
    assert other.transit_model(JobParams(auto_color=True)).lines == view.lines
    assert build_line_catalog(other) == [row]
    assert normalize.call_count == resolve.call_count == 1
    other.transit_model(JobParams(station_merge={"merge_enabled": False}))
    assert normalize.call_count == 2 and resolve.call_count == 1
    other.release()
    assert build_line_catalog(session) == [row]
    assert resolve.call_count == 1
    session.release()
    assert build_line_catalog(session) == [row]
    assert resolve.call_count == 2


def _make_bus_document():
    from csmodernmap.cmm import MapDocument
    return MapDocument.from_dict({
        "schema_version": "cmm-v1",
        "metadata": {"origin": {"game": "cs2", "city_name": "BusTest"}},
        "nodes": [
            {"id": 1, "pos": [0, 0, 0]},
            {"id": 2, "pos": [200, 0, 0]},
            {"id": 3, "pos": [400, 0, 0]},
            {"id": 4, "pos": [200, 0, 120]},
        ],
        "networks": [
            {"id": 10, "kind": "ROAD", "level": "BRANCH", "mode": "GROUND", "start_id": 1, "end_id": 2,
             "geometry": {"points": [[0, 0, 0], [200, 0, 0]]}},
            {"id": 11, "kind": "ROAD", "level": "BRANCH", "mode": "GROUND", "start_id": 2, "end_id": 3,
             "geometry": {"points": [[200, 0, 0], [400, 0, 0]]}},
            {"id": 12, "kind": "ROAD", "level": "BRANCH", "mode": "GROUND", "start_id": 3, "end_id": 4,
             "geometry": {"points": [[400, 0, 0], [200, 0, 120]]}},
            {"id": 13, "kind": "ROAD", "level": "BRANCH", "mode": "GROUND", "start_id": 4, "end_id": 1,
             "geometry": {"points": [[200, 0, 120], [0, 0, 0]]}},
            {"id": -1, "kind": "STOP_LINE", "transit_for": "Bus", "start_id": 1, "end_id": 2,
             "geometry": {"points": [[0, 0, 0], [200, 0, 0]]}},
            {"id": -2, "kind": "STOP_LINE", "transit_for": "Bus", "start_id": 2, "end_id": 3,
             "geometry": {"points": [[200, 0, 0], [400, 0, 0]]}},
            {"id": -3, "kind": "STOP_LINE", "transit_for": "Bus", "start_id": 3, "end_id": 2,
             "geometry": {"points": [[400, 0, 0], [200, 0, 0]]}},
            {"id": -4, "kind": "STOP_LINE", "transit_for": "Bus", "start_id": 2, "end_id": 1,
             "geometry": {"points": [[200, 0, 0], [0, 0, 0]]}},
            {"id": -5, "kind": "STOP_LINE", "transit_for": "Bus", "start_id": 3, "end_id": 4,
             "geometry": {"points": [[400, 0, 0], [200, 0, 120]]}},
            {"id": -6, "kind": "STOP_LINE", "transit_for": "Bus", "start_id": 4, "end_id": 1,
             "geometry": {"points": [[200, 0, 120], [0, 0, 0]]}},
        ],
        "stops": [
            {"id": 1, "kind": "Bus", "position": [0, 0, 0], "name": {"text": "A", "source": "custom"}, "network_node_id": 1},
            {"id": 2, "kind": "Bus", "position": [200, 0, 0], "name": {"text": "B", "source": "custom"}, "network_node_id": 2},
            {"id": 3, "kind": "Bus", "position": [400, 0, 0], "name": {"text": "C", "source": "custom"}, "network_node_id": 3},
            {"id": 4, "kind": "Bus", "position": [200, 0, 120], "name": {"text": "D", "source": "custom"}, "network_node_id": 4},
        ],
        "transit_lines": [
            {"id": 101, "kind": "Bus", "name": "B1", "user_color": [255, 0, 0, 255]},
            {"id": 102, "kind": "Bus", "name": "B2", "user_color": [0, 128, 255, 255]},
        ],
        "routes": [
            {
                "id": 1001, "line_id": 101, "stop_ids": [1, 2, 3, 2], "is_closed": True,
                "geometry_kind": "path_chain",
                "path_segment_ids": [-1, -2, -3, -4],
                "legs": [
                    {"from_stop_index": 0, "to_stop_index": 1, "path_segment_ids": [-1]},
                    {"from_stop_index": 1, "to_stop_index": 2, "path_segment_ids": [-2]},
                    {"from_stop_index": 2, "to_stop_index": 3, "path_segment_ids": [-3]},
                    {"from_stop_index": 3, "to_stop_index": 0, "path_segment_ids": [-4]},
                ],
            },
            {
                "id": 1002, "line_id": 102, "stop_ids": [1, 2, 3, 4], "is_closed": True,
                "geometry_kind": "path_chain",
                "path_segment_ids": [-1, -2, -5, -6],
                "legs": [
                    {"from_stop_index": 0, "to_stop_index": 1, "path_segment_ids": [-1]},
                    {"from_stop_index": 1, "to_stop_index": 2, "path_segment_ids": [-2]},
                    {"from_stop_index": 2, "to_stop_index": 3, "path_segment_ids": [-5]},
                    {"from_stop_index": 3, "to_stop_index": 0, "path_segment_ids": [-6]},
                ],
            },
        ],
    })


def test_bus_display_follows_selection_but_not_line_color():
    session = DocumentSession(_make_bus_document())
    layout = session.bus_corridors(session.transit_model())
    assert set(layout[0]) == {101, 102}
    background = session.for_background_render()
    assert background.bus_corridors(background.transit_model(JobParams(auto_color=True))) is layout
    one = background.transit_model(JobParams(enabled_line_ids=(101,)))
    assert set(background.bus_corridors(one)[0]) == {101}
    assert session.bus_corridors(session.transit_model()) is layout


def test_engine_without_road_or_zone_render_does_not_import_qt():
    import subprocess
    import sys
    code = """
import sys
sys.modules['PySide6'] = None
from csmodernmap.winui_engine import EngineServer
from csmodernmap.zone_geometry import functional_zone_geometries
from csmodernmap.engine.exports import result_warnings
assert list(functional_zone_geometries([])) == []
assert not result_warnings({})
"""
    subprocess.run([sys.executable, "-c", code], check=True, cwd=Path(__file__).resolve().parents[2] /
                   "dev" / "CSLModernMapRenderer")
